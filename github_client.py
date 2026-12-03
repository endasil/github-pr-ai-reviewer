import re
from urllib.parse import quote

import requests

GITHUB_API_URL = "https://api.github.com"
REQUEST_TIMEOUT_SECONDS = 30
PAGE_SIZE = 100

OWNER_PATTERN = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
NAME_PATTERN = r"[A-Za-z0-9._-]+"
SHORT_FORM = re.compile(rf"^({OWNER_PATTERN})/({NAME_PATTERN})$")
URL_FORM = re.compile(rf"^(?:https?://)?(?:www\.)?github\.com/({OWNER_PATTERN})/({NAME_PATTERN})(?:/.*)?$", re.IGNORECASE)


def parse_repository(text):
    cleaned = text.strip().rstrip("/")
    match = SHORT_FORM.match(cleaned) or URL_FORM.match(cleaned)
    if match is None:
        raise ValueError("Write a repository as owner/repo or as a GitHub URL.")
    owner, name = match.groups()
    return owner, name.removesuffix(".git")


class GitHubError(Exception):
    def __init__(self, status_code, message):
        super().__init__(f"GitHub answered {status_code}: {message}")
        self.status_code = status_code


class GitHubClient:
    def __init__(self, token):
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    def _send(self, method, url, **kwargs):
        response = self._session.request(method, url, timeout=REQUEST_TIMEOUT_SECONDS, **kwargs)
        if not response.ok:
            message = response.text
            if response.headers.get("Content-Type", "").startswith("application/json"):
                message = response.json().get("message", response.text)
            raise GitHubError(response.status_code, message)
        return response

    def _get_all_pages(self, path):
        items = []
        url = f"{GITHUB_API_URL}{path}"
        params = {"per_page": PAGE_SIZE}
        while url is not None:
            response = self._send("GET", url, params=params)
            items.extend(response.json())
            # The "next" link already contains the page parameters.
            params = None
            url = response.links.get("next", {}).get("url")
        return items

    def get_repository(self, owner, name):
        return self._send("GET", f"{GITHUB_API_URL}/repos/{owner}/{name}").json()

    def list_open_pull_requests(self, owner, name):
        return self._get_all_pages(f"/repos/{owner}/{name}/pulls?state=open")

    def get_pull_request(self, owner, name, number):
        return self._send("GET", f"{GITHUB_API_URL}/repos/{owner}/{name}/pulls/{number}").json()

    def list_pull_request_files(self, owner, name, number):
        return self._get_all_pages(f"/repos/{owner}/{name}/pulls/{number}/files")

    def get_file_content(self, owner, name, path, ref):
        response = self._send(
            "GET",
            f"{GITHUB_API_URL}/repos/{owner}/{name}/contents/{quote(path)}",
            params={"ref": ref},
            headers={"Accept": "application/vnd.github.raw+json"},
        )
        return response.text

    def create_review(self, owner, name, number, commit_sha, body, comments):
        response = self._send(
            "POST",
            f"{GITHUB_API_URL}/repos/{owner}/{name}/pulls/{number}/reviews",
            json={"commit_id": commit_sha, "body": body, "event": "COMMENT", "comments": comments},
        )
        return response.json()["html_url"]
