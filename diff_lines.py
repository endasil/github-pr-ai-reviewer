import re
from dataclasses import dataclass

HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


@dataclass
class DiffLines:
    # Line numbers in the new file that the diff shows. GitHub accepts review comments only on these.
    commentable: set
    # Line numbers in the new file that the pull request added or changed.
    added: set


def parse_patch(patch):
    commentable = set()
    added = set()
    new_line = None
    for row in patch.splitlines():
        header = HUNK_HEADER.match(row)
        if header:
            new_line = int(header.group(1))
            continue
        if new_line is None:
            raise ValueError("The patch does not start with a hunk header.")
        if row.startswith("-") or row.startswith("\\"):
            continue
        if row.startswith("+"):
            added.add(new_line)
        commentable.add(new_line)
        new_line += 1
    return DiffLines(commentable, added)


# Returns None when GitHub accepts a comment on the lines, else the reason it does not.
def unpostable_reason(start_line, end_line, diff_lines):
    if all(line in diff_lines.commentable for line in range(start_line, end_line + 1)):
        return None
    if start_line == end_line:
        return f"Line {start_line} is not part of the diff, so GitHub does not accept a comment on it."
    return f"Lines {start_line}–{end_line} are not part of the diff, so GitHub does not accept a comment on them."
