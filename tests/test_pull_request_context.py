import worker


def changed_file(filename, patch):
    return {"filename": filename, "status": "modified", "patch": patch}


def test_a_diff_after_the_character_limit_shows_only_as_a_file_name_so_the_prompt_fits_the_context(monkeypatch):
    monkeypatch.setattr(worker, "MAX_DIFF_CHARACTERS", 100)
    changed_files = [
        changed_file("small.py", "@@ -1 +1 @@\n+x = 1"),
        changed_file("large.py", "@@ -1 +1 @@\n+" + "y" * 200),
    ]

    context = worker.build_pull_request_context("Add feature", "Adds a feature.", changed_files)

    assert "--- small.py" in context
    assert "--- large.py" not in context
    assert context.endswith("Changed files without a diff here:\nlarge.py")


def test_a_lock_file_shows_only_as_a_file_name_because_its_diff_has_no_value_for_the_review():
    changed_files = [changed_file("package-lock.json", "@@ -1 +1 @@\n+{}")]

    context = worker.build_pull_request_context("Update packages", None, changed_files)

    assert "Description:\n(none)" in context
    assert context.endswith("Changed files without a diff here:\npackage-lock.json")
