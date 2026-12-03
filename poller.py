import logging
import threading
import time

import requests

import db
from github_client import GitHubError

logger = logging.getLogger(__name__)


def to_pull_request_summary(pull):
    return {
        "number": pull["number"],
        "title": pull["title"],
        "author": pull["user"]["login"],
        "is_draft": pull["draft"],
        "head_sha": pull["head"]["sha"],
        "html_url": pull["html_url"],
    }


class Poller:
    def __init__(self, github, worker, interval_seconds):
        self._github = github
        self._worker = worker
        self._interval_seconds = interval_seconds
        self._polling_lock = threading.Lock()
        self._polling_ids = set()

    def start(self):
        threading.Thread(target=self._run, name="poller", daemon=True).start()

    def is_polling(self, repository_id):
        with self._polling_lock:
            return repository_id in self._polling_ids

    def poll_in_background(self, repository_id):
        threading.Thread(target=self._poll_by_id, args=(repository_id,), daemon=True).start()

    def _poll_by_id(self, repository_id):
        repository = db.get_repository(repository_id)
        if repository is None:
            return
        self.poll_repository(repository)

    def _run(self):
        while True:
            for repository in db.list_repositories():
                if not repository["paused"]:
                    self.poll_repository(repository)
            time.sleep(self._interval_seconds)

    def poll_repository(self, repository):
        with self._polling_lock:
            if repository["id"] in self._polling_ids:
                return
            self._polling_ids.add(repository["id"])

        try:
            self._poll(repository)
        except Exception:
            logger.exception("Poll of %s failed", repository["full_name"])
            db.record_poll_error(repository["id"], "The poll failed with an error in the server. See the server log.")
        finally:
            with self._polling_lock:
                self._polling_ids.discard(repository["id"])

    def _poll(self, repository):
        try:
            pulls = self._github.list_open_pull_requests(repository["owner"], repository["name"])
        except (GitHubError, requests.RequestException) as error:
            db.record_poll_error(repository["id"], str(error))
            return

        pull_requests = [to_pull_request_summary(pull) for pull in pulls]
        queued_count = db.sync_open_pull_requests(repository["id"], pull_requests)
        db.record_poll_success(repository["id"], len(pull_requests))
        if queued_count > 0:
            self._worker.wake()
