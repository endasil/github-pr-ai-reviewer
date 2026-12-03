import pytest

from github_client import parse_repository


def test_owner_and_name_are_read_from_the_short_form_because_that_is_how_github_writes_a_repository():
    assert parse_repository("endasil/game-server") == ("endasil", "game-server")


def test_pull_request_url_gives_its_repository_because_people_paste_links_from_any_page_of_the_repository():
    assert parse_repository("https://github.com/endasil/game-server/pull/42") == ("endasil", "game-server")


def test_dot_git_is_removed_from_a_clone_url_because_the_api_name_of_the_repository_has_no_dot_git():
    assert parse_repository("https://github.com/endasil/game-server.git") == ("endasil", "game-server")


def test_text_without_a_repository_name_is_rejected_because_github_needs_both_owner_and_name():
    with pytest.raises(ValueError):
        parse_repository("endasil")
