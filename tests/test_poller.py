import pytest

import db
from github_client import GitHubError
from poller import Poller

POLL_INTERVAL_SECONDS = 60


class FakeGitHub:
    def __init__(self):
        self.open_pulls = []
        self.error = None

    def list_open_pull_requests(self, owner, name):
        if self.error is not None:
            raise self.error
        return self.open_pulls


class FakeWorker:
    def __init__(self):
        self.wake_count = 0

    def wake(self):
        self.wake_count += 1


def pull(number, head_sha):
    return {
        "number": number,
        "title": f"Pull request {number}",
        "user": {"login": "anna"},
        "draft": False,
        "head": {"sha": head_sha},
        "html_url": f"https://github.com/endasil/game-server/pull/{number}",
    }


@pytest.fixture
def github():
    return FakeGitHub()


@pytest.fixture
def worker():
    return FakeWorker()


@pytest.fixture
def poller(database, github, worker):
    return Poller(github, worker, POLL_INTERVAL_SECONDS)


@pytest.fixture
def repository(database):
    return db.add_repository("endasil", "game-server")


def queued_heads():
    return [(review["pr_number"], review["head_sha"]) for review in db.list_queued_reviews()]


def test_open_pull_request_is_queued_and_the_worker_woken_because_its_head_commit_has_no_review(poller, github, worker, repository):
    github.open_pulls = [pull(1, "aaa")]

    poller.poll_repository(repository)

    assert queued_heads() == [(1, "aaa")]
    assert worker.wake_count == 1


def test_same_commit_is_not_queued_again_because_a_review_for_that_commit_already_exists(poller, github, worker, repository):
    github.open_pulls = [pull(1, "aaa")]

    poller.poll_repository(repository)
    poller.poll_repository(repository)

    assert queued_heads() == [(1, "aaa")]
    assert worker.wake_count == 1


def test_failed_review_is_not_queued_again_because_a_retry_is_something_the_user_starts(poller, github, repository):
    github.open_pulls = [pull(1, "aaa")]
    poller.poll_repository(repository)
    review = db.claim_next_queued_review()
    db.fail_review(review["id"], "Connection refused")

    poller.poll_repository(repository)

    assert queued_heads() == []


def test_new_commit_replaces_the_queued_review_because_the_old_commit_is_not_the_head_of_the_pull_request(poller, github, repository):
    github.open_pulls = [pull(1, "aaa")]
    poller.poll_repository(repository)

    github.open_pulls = [pull(1, "bbb")]
    poller.poll_repository(repository)

    assert queued_heads() == [(1, "bbb")]


def test_closed_pull_request_is_removed_from_the_queue_because_github_does_not_list_it_as_open(poller, github, repository):
    github.open_pulls = [pull(1, "aaa")]
    poller.poll_repository(repository)

    github.open_pulls = []
    poller.poll_repository(repository)

    assert queued_heads() == []


def test_github_error_is_saved_on_the_repository_because_the_page_shows_it_in_the_repository_list(poller, github, repository):
    github.error = GitHubError(500, "Server Error")

    poller.poll_repository(repository)

    assert db.get_repository(repository["id"])["last_error"] == "GitHub answered 500: Server Error"


def test_successful_poll_clears_the_saved_error_because_the_error_is_from_an_earlier_poll(poller, github, repository):
    github.error = GitHubError(500, "Server Error")
    poller.poll_repository(repository)

    github.error = None
    poller.poll_repository(repository)

    assert db.get_repository(repository["id"])["last_error"] is None
