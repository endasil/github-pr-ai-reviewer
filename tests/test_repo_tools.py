import json
import subprocess

import pytest

from repo_tools import MAX_READ_LINES, RepositoryTools


@pytest.fixture
def repository(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("\n".join(f"line {number}" for number in range(1, 501)))
    (tmp_path / "README.md").write_text("calls start_server here\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    return RepositoryTools(tmp_path)


def run(tools, name, **arguments):
    return tools.run(name, json.dumps(arguments))


def test_read_file_stops_at_the_line_limit_so_one_call_cannot_fill_the_context(repository):
    result = run(repository, "read_file", path="src/app.py", start_line=1, end_line=500)

    assert result.startswith(f"src/app.py has 500 lines. Lines 1-{MAX_READ_LINES}:")
    assert result.endswith(f"{MAX_READ_LINES}: line {MAX_READ_LINES}")


def test_read_file_refuses_a_path_outside_the_repository_because_the_model_must_see_only_the_checkout(repository):
    result = run(repository, "read_file", path="../secret.txt", start_line=1, end_line=10)

    assert result == "The path ../secret.txt is not inside the repository."


def test_read_file_refuses_the_git_folder_because_it_contains_the_remote_config(repository):
    result = run(repository, "read_file", path=".git/config", start_line=1, end_line=10)

    assert result == "The path .git/config is not inside the repository."


def test_search_code_returns_path_and_line_number_so_the_model_can_read_the_match_next(repository):
    assert run(repository, "search_code", text="start_server") == "README.md:1:calls start_server here"


def test_search_code_tells_the_model_when_no_file_contains_the_text_because_git_grep_exits_with_1(repository):
    assert run(repository, "search_code", text="missing_name") == "No file contains missing_name."


def test_list_directory_marks_folders_and_hides_the_git_folder(repository):
    assert run(repository, "list_directory", path="") == "src/\nREADME.md"


def test_bad_arguments_are_returned_to_the_model_as_text_so_it_can_try_again(repository):
    result = repository.run("read_file", '{"path": "src/app.py"}')

    assert result.startswith("The arguments are not valid for read_file:")
