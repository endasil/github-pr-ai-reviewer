import logging
import threading
from pathlib import PurePosixPath

import db
import reviewer
from diff_lines import parse_patch, unpostable_reason
from repo_tools import RepositoryTools

IDLE_WAIT_SECONDS = 30
MAX_DIFF_CHARACTERS = 60_000

LOCK_FILE_NAMES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "Pipfile.lock",
    "Cargo.lock",
    "composer.lock",
    "Gemfile.lock",
    "go.sum",
}

logger = logging.getLogger(__name__)


def find_skip_reason(changed_file):
    if changed_file["status"] == "removed":
        return "The pull request deletes this file."
    if PurePosixPath(changed_file["filename"]).name in LOCK_FILE_NAMES:
        return "This is a lock file."
    if "patch" not in changed_file:
        return "GitHub shows no diff for this file. The file is binary or the diff is too large."
    return None


# Returns the title, the description and the diffs of the changed files, as text for the model.
# A file without a diff, or a diff after MAX_DIFF_CHARACTERS, shows only as a file name.
def build_pull_request_context(title, description, changed_files):
    diff_sections = []
    files_without_diff = []
    diff_characters = 0
    for changed_file in changed_files:
        section = None
        if find_skip_reason(changed_file) is None:
            section = f"--- {changed_file['filename']}\n{changed_file['patch']}"
        if section is None or diff_characters + len(section) > MAX_DIFF_CHARACTERS:
            files_without_diff.append(changed_file["filename"])
            continue
        diff_sections.append(section)
        diff_characters += len(section)

    sections = [f"Pull request: {title}", f"Description:\n{description or '(none)'}"]
    sections.append("Diffs of the changed files:\n\n" + "\n\n".join(diff_sections))
    if files_without_diff:
        sections.append("Changed files without a diff here:\n" + "\n".join(files_without_diff))
    return "\n\n".join(sections)


def skipped_file(filename, reason):
    return {"filename": filename, "status": "skipped", "skip_reason": reason, "summary": None, "comments": []}


def format_comment_body(comment):
    body = f"**{comment['title']}**\n_{comment['severity'].capitalize()} · {comment['category']}_\n\n{comment['suggestion']}"
    if comment["replacement_code"]:
        body += f"\n\n```suggestion\n{comment['replacement_code']}\n```"
    return body


def build_review_comments(file_results):
    review_comments = []
    for file_result in file_results:
        for comment in file_result["comments"]:
            if not comment["posted"]:
                continue
            review_comment = {
                "path": file_result["filename"],
                "line": comment["end_line"],
                "side": "RIGHT",
                "body": format_comment_body(comment),
            }
            if comment["line"] != comment["end_line"]:
                review_comment["start_line"] = comment["line"]
                review_comment["start_side"] = "RIGHT"
            review_comments.append(review_comment)
    return review_comments


def build_review_body(summary, file_results):
    sections = [summary]

    skipped = [file_result for file_result in file_results if file_result["status"] == "skipped"]
    if skipped:
        skipped_lines = [f"- `{file_result['filename']}`: {file_result['skip_reason']}" for file_result in skipped]
        sections.append("**Files the tool did not review**\n" + "\n".join(skipped_lines))

    unposted_lines = [
        f"- `{file_result['filename']}` lines {comment['line']}–{comment['end_line']}: **{comment['title']}** {comment['suggestion']}"
        for file_result in file_results
        for comment in file_result["comments"]
        if not comment["posted"]
    ]
    if unposted_lines:
        sections.append("**Comments on lines outside the diff**\n" + "\n".join(unposted_lines))

    sections.append(f"_Review by {reviewer.LLM_MODEL} ({reviewer.LLM_PROVIDER})._")
    return "\n\n".join(sections)


class ReviewWorker:
    def __init__(self, github, checkouts):
        self._github = github
        self._checkouts = checkouts
        self._wake_event = threading.Event()
        self._progress_lock = threading.Lock()
        self._progress = None

    def start(self):
        threading.Thread(target=self._run, name="review-worker", daemon=True).start()

    def wake(self):
        self._wake_event.set()

    def current_progress(self):
        with self._progress_lock:
            if self._progress is None:
                return None
            return dict(self._progress)

    def _set_progress(self, **changes):
        with self._progress_lock:
            self._progress.update(changes)

    def _run(self):
        while True:
            # Cleared before the claim, so a wake() during the claim is not lost.
            self._wake_event.clear()
            review = db.claim_next_queued_review()
            if review is None:
                self._wake_event.wait(IDLE_WAIT_SECONDS)
                continue

            with self._progress_lock:
                self._progress = {
                    "review_id": review["id"],
                    "step": "diff",
                    "files_done": 0,
                    "files_total": 0,
                    "current_file": None,
                }
            try:
                self._review_pull_request(review)
            except Exception as error:
                logger.exception("Review of %s #%s failed", review["repository"], review["pr_number"])
                db.fail_review(review["id"], str(error))
            finally:
                with self._progress_lock:
                    self._progress = None

    def _review_pull_request(self, review):
        pull_request = self._github.get_pull_request(review["owner"], review["name"], review["pr_number"])
        changed_files = self._github.list_pull_request_files(review["owner"], review["name"], review["pr_number"])
        checkout_folder = self._checkouts.check_out(review["owner"], review["name"], review["pr_number"], review["head_sha"])
        repository_tools = RepositoryTools(checkout_folder)
        pull_request_context = build_pull_request_context(review["title"], pull_request["body"], changed_files)
        self._set_progress(step="files", files_total=len(changed_files))

        file_results = []
        tokens = 0
        for changed_file in changed_files:
            self._set_progress(current_file=changed_file["filename"])
            file_result, file_tokens = self._review_changed_file(
                review, changed_file, pull_request_context, repository_tools
            )
            file_results.append(file_result)
            tokens += file_tokens
            self._set_progress(files_done=len(file_results))

        reviewed_files = [file_result for file_result in file_results if file_result["status"] == "reviewed"]
        summary, summary_tokens = reviewer.summarize_pull_request(review["title"], reviewed_files)
        tokens += summary_tokens

        self._set_progress(step="post", current_file=None)
        github_review_url = self._github.create_review(
            review["owner"],
            review["name"],
            review["pr_number"],
            review["head_sha"],
            build_review_body(summary, file_results),
            build_review_comments(file_results),
        )
        db.finish_review(review["id"], summary, file_results, reviewer.LLM_MODEL, tokens, github_review_url)

    # Returns (file result, tokens).
    def _review_changed_file(self, review, changed_file, pull_request_context, repository_tools):
        filename = changed_file["filename"]
        skip_reason = find_skip_reason(changed_file)
        if skip_reason is not None:
            return skipped_file(filename, skip_reason), 0

        diff_lines = parse_patch(changed_file["patch"])
        if not diff_lines.added:
            return skipped_file(filename, "The pull request only removes lines in this file."), 0

        content = self._github.get_file_content(review["owner"], review["name"], filename, review["head_sha"])
        if len(content) > reviewer.MAX_FILE_CHARACTERS:
            return skipped_file(filename, f"The file has more than {reviewer.MAX_FILE_CHARACTERS} characters."), 0

        try:
            file_review, tokens = reviewer.review_file(
                pull_request_context, filename, content, diff_lines.added, repository_tools
            )
        except reviewer.ModelAnswerError as error:
            return skipped_file(filename, str(error)), 0

        for comment in file_review["comments"]:
            reason = unpostable_reason(comment["line"], comment["end_line"], diff_lines)
            comment["posted"] = reason is None
            comment["not_posted_reason"] = reason

        return {
            "filename": filename,
            "status": "reviewed",
            "skip_reason": None,
            "summary": file_review["summary"],
            "comments": file_review["comments"],
        }, tokens
