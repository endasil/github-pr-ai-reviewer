import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = os.environ.get("DB_PATH") or str(Path(__file__).parent / "git-review.db")
RECENT_REVIEW_LIMIT = 20
CONNECT_TIMEOUT_SECONDS = 10

SCHEMA_SQL = """
  CREATE TABLE IF NOT EXISTS repositories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner TEXT NOT NULL,
    name TEXT NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_polled_at TEXT,
    last_error TEXT,
    open_pr_count INTEGER,
    UNIQUE (owner, name)
  );

  CREATE TABLE IF NOT EXISTS pr_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repository_id INTEGER NOT NULL REFERENCES repositories (id) ON DELETE CASCADE,
    pr_number INTEGER NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL,
    is_draft INTEGER NOT NULL,
    head_sha TEXT NOT NULL,
    html_url TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    summary TEXT,
    files_json TEXT,
    comment_count INTEGER,
    posted_comment_count INTEGER,
    github_review_url TEXT,
    model TEXT,
    tokens INTEGER,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    UNIQUE (repository_id, pr_number, head_sha)
  );
"""

REVIEW_SELECT_SQL = """
  SELECT pr_reviews.*, repositories.owner, repositories.name
  FROM pr_reviews
  JOIN repositories ON repositories.id = pr_reviews.repository_id
"""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Flask serves each request on its own thread. A sqlite3 connection only works on the thread that opened it.
def _connect():
    connection = sqlite3.connect(DB_PATH, timeout=CONNECT_TIMEOUT_SECONDS)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    with closing(_connect()) as connection, connection:
        connection.executescript(SCHEMA_SQL)
        # A review that was running when the server stopped starts again from the first file.
        connection.execute("UPDATE pr_reviews SET status = 'queued', started_at = NULL WHERE status = 'running'")


def _repository_dict(row):
    return {
        "id": row["id"],
        "owner": row["owner"],
        "name": row["name"],
        "full_name": f"{row['owner']}/{row['name']}",
        "html_url": f"https://github.com/{row['owner']}/{row['name']}",
        "paused": bool(row["paused"]),
        "last_polled_at": row["last_polled_at"],
        "last_error": row["last_error"],
        "open_pr_count": row["open_pr_count"],
    }


def add_repository(owner, name):
    with closing(_connect()) as connection, connection:
        row = connection.execute(
            "INSERT INTO repositories (owner, name, created_at) VALUES (?, ?, ?) RETURNING *",
            (owner, name, _now()),
        ).fetchone()
    return _repository_dict(row)


def list_repositories():
    with closing(_connect()) as connection:
        rows = connection.execute("SELECT * FROM repositories ORDER BY created_at DESC, id DESC").fetchall()
    return [_repository_dict(row) for row in rows]


def get_repository(repository_id):
    with closing(_connect()) as connection:
        row = connection.execute("SELECT * FROM repositories WHERE id = ?", (repository_id,)).fetchone()
    if row is None:
        return None
    return _repository_dict(row)


def delete_repository(repository_id):
    with closing(_connect()) as connection, connection:
        connection.execute("DELETE FROM repositories WHERE id = ?", (repository_id,))


def set_repository_paused(repository_id, paused):
    with closing(_connect()) as connection, connection:
        connection.execute("UPDATE repositories SET paused = ? WHERE id = ?", (int(paused), repository_id))


def record_poll_success(repository_id, open_pr_count):
    with closing(_connect()) as connection, connection:
        connection.execute(
            "UPDATE repositories SET last_polled_at = ?, last_error = NULL, open_pr_count = ? WHERE id = ?",
            (_now(), open_pr_count, repository_id),
        )


def record_poll_error(repository_id, error):
    with closing(_connect()) as connection, connection:
        connection.execute(
            "UPDATE repositories SET last_polled_at = ?, last_error = ? WHERE id = ?",
            (_now(), error, repository_id),
        )


# Queues each open pull request whose head commit has no review yet.
# Deletes each queued review whose commit is not the head of an open pull request.
# Returns the number of new queued reviews.
def sync_open_pull_requests(repository_id, pull_requests):
    open_heads = {(pull["number"], pull["head_sha"]) for pull in pull_requests}
    queued_count = 0
    with closing(_connect()) as connection, connection:
        for pull in pull_requests:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO pr_reviews
                  (repository_id, pr_number, title, author, is_draft, head_sha, html_url, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?)
                """,
                (
                    repository_id,
                    pull["number"],
                    pull["title"],
                    pull["author"],
                    int(pull["is_draft"]),
                    pull["head_sha"],
                    pull["html_url"],
                    _now(),
                ),
            )
            queued_count += cursor.rowcount

        queued_rows = connection.execute(
            "SELECT id, pr_number, head_sha FROM pr_reviews WHERE repository_id = ? AND status = 'queued'",
            (repository_id,),
        ).fetchall()
        for row in queued_rows:
            if (row["pr_number"], row["head_sha"]) not in open_heads:
                connection.execute("DELETE FROM pr_reviews WHERE id = ?", (row["id"],))
    return queued_count


def _review_dict(row, include_files=False):
    review = {
        "id": row["id"],
        "repository_id": row["repository_id"],
        "owner": row["owner"],
        "name": row["name"],
        "repository": f"{row['owner']}/{row['name']}",
        "pr_number": row["pr_number"],
        "title": row["title"],
        "author": row["author"],
        "is_draft": bool(row["is_draft"]),
        "head_sha": row["head_sha"],
        "html_url": row["html_url"],
        "status": row["status"],
        "error": row["error"],
        "summary": row["summary"],
        "comment_count": row["comment_count"],
        "posted_comment_count": row["posted_comment_count"],
        "github_review_url": row["github_review_url"],
        "model": row["model"],
        "tokens": row["tokens"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }
    if include_files:
        review["files"] = []
        if row["files_json"] is not None:
            review["files"] = json.loads(row["files_json"])
    return review


def get_review(review_id, include_files=False):
    with closing(_connect()) as connection:
        row = connection.execute(f"{REVIEW_SELECT_SQL} WHERE pr_reviews.id = ?", (review_id,)).fetchone()
    if row is None:
        return None
    return _review_dict(row, include_files)


def claim_next_queued_review():
    with closing(_connect()) as connection, connection:
        row = connection.execute("SELECT id FROM pr_reviews WHERE status = 'queued' ORDER BY id LIMIT 1").fetchone()
        if row is None:
            return None
        connection.execute(
            "UPDATE pr_reviews SET status = 'running', started_at = ?, error = NULL WHERE id = ?",
            (_now(), row["id"]),
        )
    return get_review(row["id"])


def finish_review(review_id, summary, files, model, tokens, github_review_url):
    comments = [comment for reviewed_file in files for comment in reviewed_file["comments"]]
    posted_comments = [comment for comment in comments if comment["posted"]]
    with closing(_connect()) as connection, connection:
        connection.execute(
            """
            UPDATE pr_reviews
            SET status = 'posted', summary = ?, files_json = ?, comment_count = ?, posted_comment_count = ?,
                model = ?, tokens = ?, github_review_url = ?, finished_at = ?
            WHERE id = ?
            """,
            (
                summary,
                json.dumps(files, ensure_ascii=False),
                len(comments),
                len(posted_comments),
                model,
                tokens,
                github_review_url,
                _now(),
                review_id,
            ),
        )


def fail_review(review_id, error):
    with closing(_connect()) as connection, connection:
        connection.execute(
            "UPDATE pr_reviews SET status = 'failed', error = ?, finished_at = ? WHERE id = ?",
            (error, _now(), review_id),
        )


# Returns False when the review is not failed, because only a failed review can run again.
def retry_review(review_id):
    with closing(_connect()) as connection, connection:
        cursor = connection.execute(
            """
            UPDATE pr_reviews
            SET status = 'queued', error = NULL, started_at = NULL, finished_at = NULL
            WHERE id = ? AND status = 'failed'
            """,
            (review_id,),
        )
    return cursor.rowcount == 1


def list_queued_reviews():
    with closing(_connect()) as connection:
        rows = connection.execute(f"{REVIEW_SELECT_SQL} WHERE status = 'queued' ORDER BY pr_reviews.id").fetchall()
    return [_review_dict(row) for row in rows]


def list_recent_reviews():
    with closing(_connect()) as connection:
        rows = connection.execute(
            f"{REVIEW_SELECT_SQL} WHERE status IN ('posted', 'failed') ORDER BY finished_at DESC, pr_reviews.id DESC LIMIT ?",
            (RECENT_REVIEW_LIMIT,),
        ).fetchall()
    return [_review_dict(row) for row in rows]
