import pytest

from diff_lines import parse_patch, unpostable_reason

TWO_HUNK_PATCH = "\n".join([
    "@@ -10,4 +10,5 @@ def login():",
    " context 10",
    "-old 11",
    "+new 11",
    "+new 12",
    " context 13",
    " context 14",
    "@@ -40,2 +41,2 @@",
    " context 41",
    "-old 42",
    "+new 42",
])


def test_added_lines_get_their_numbers_in_the_new_file_because_the_model_and_github_both_use_new_file_numbers():
    assert parse_patch(TWO_HUNK_PATCH).added == {11, 12, 42}


def test_only_lines_inside_hunks_are_commentable_because_github_rejects_comments_on_lines_the_diff_does_not_show():
    assert parse_patch(TWO_HUNK_PATCH).commentable == {10, 11, 12, 13, 14, 41, 42}


def test_no_newline_marker_is_skipped_because_it_is_not_a_line_of_the_file():
    patch = "@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n\\ No newline at end of file"

    diff_lines = parse_patch(patch)

    assert diff_lines.added == {1}
    assert diff_lines.commentable == {1}


def test_patch_without_a_hunk_header_is_rejected_because_its_line_numbers_are_unknown():
    with pytest.raises(ValueError):
        parse_patch("+new line")


def test_comment_inside_one_hunk_is_posted_because_github_accepts_every_line_of_it():
    assert unpostable_reason(11, 13, parse_patch(TWO_HUNK_PATCH)) is None


def test_comment_that_reaches_past_the_hunk_is_not_posted_because_one_such_comment_makes_github_reject_the_whole_review():
    reason = unpostable_reason(13, 16, parse_patch(TWO_HUNK_PATCH))

    assert reason == "Lines 13–16 are not part of the diff, so GitHub does not accept a comment on them."
