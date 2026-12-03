import logging
import os
import sqlite3
from pathlib import Path

import requests
from flask import Flask, jsonify, request, send_from_directory

import db
import reviewer
from github_client import GitHubClient, GitHubError, parse_repository
from poller import Poller
from repo_checkout import RepositoryCheckouts
from worker import ReviewWorker

PORT = int(os.environ.get("PORT") or 3000)
PUBLIC_DIR = Path(__file__).parent / "public"
POLL_INTERVAL_SECONDS = 60

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN")
if not GITHUB_TOKEN:
    raise RuntimeError(
        "GITHUB_TOKEN needs to be set. The token needs read access to code and read/write access to pull requests."
    )

app = Flask(__name__, static_folder=str(PUBLIC_DIR), static_url_path="")
github = GitHubClient(GITHUB_TOKEN)
worker = ReviewWorker(github, RepositoryCheckouts(GITHUB_TOKEN))
poller = Poller(github, worker, POLL_INTERVAL_SECONDS)


def error_response(message, status_code):
    return jsonify({"error": message}), status_code


@app.errorhandler(404)
def not_found(error):
    if request.path.startswith("/api/"):
        return error_response("Not found.", 404)
    return error


@app.get("/")
def index():
    return send_from_directory(PUBLIC_DIR, "index.html")


def build_current_review():
    progress = worker.current_progress()
    if progress is None:
        return None
    review = db.get_review(progress["review_id"])
    if review is None:
        return None
    return {**review, **progress}


@app.get("/api/status")
def status():
    current_review = build_current_review()
    repositories = []
    for repository in db.list_repositories():
        reviewing_pr_number = None
        if current_review is not None and current_review["repository_id"] == repository["id"]:
            reviewing_pr_number = current_review["pr_number"]
        repositories.append({
            **repository,
            "polling": poller.is_polling(repository["id"]),
            "reviewing_pr_number": reviewing_pr_number,
        })

    return jsonify({
        "provider": reviewer.LLM_PROVIDER,
        "model": reviewer.LLM_MODEL,
        "poll_interval_seconds": POLL_INTERVAL_SECONDS,
        "repositories": repositories,
        "current_review": current_review,
        "queue": db.list_queued_reviews(),
        "recent_reviews": db.list_recent_reviews(),
    })


@app.post("/api/repositories")
def add_repository():
    body = request.get_json(silent=True)
    text = None
    if isinstance(body, dict):
        text = body.get("repository")
    if not isinstance(text, str) or not text.strip():
        return error_response("Write a repository as owner/repo or as a GitHub URL.", 400)

    try:
        owner, name = parse_repository(text)
    except ValueError as error:
        return error_response(str(error), 400)

    try:
        github_repository = github.get_repository(owner, name)
    except GitHubError as error:
        if error.status_code == 404:
            return error_response(f"GitHub has no repository {owner}/{name}, or the token has no access to it.", 404)
        return error_response(str(error), 502)
    except requests.RequestException as error:
        return error_response(f"The server could not connect to GitHub: {error}", 502)

    # GitHub returns the exact spelling of the owner and name, also when the text had other capital letters.
    owner = github_repository["owner"]["login"]
    name = github_repository["name"]
    try:
        repository = db.add_repository(owner, name)
    except sqlite3.IntegrityError:
        return error_response(f"{owner}/{name} is already in the list.", 409)

    poller.poll_in_background(repository["id"])
    return jsonify(repository), 201


def find_repository_or_404(repository_id):
    repository = db.get_repository(repository_id)
    if repository is None:
        return None, error_response("The repository is not in the list.", 404)
    return repository, None


@app.delete("/api/repositories/<int:repository_id>")
def delete_repository(repository_id):
    repository, error = find_repository_or_404(repository_id)
    if error:
        return error
    db.delete_repository(repository["id"])
    return "", 204


@app.post("/api/repositories/<int:repository_id>/poll")
def poll_repository(repository_id):
    repository, error = find_repository_or_404(repository_id)
    if error:
        return error
    poller.poll_in_background(repository["id"])
    return "", 202


@app.post("/api/repositories/<int:repository_id>/pause")
def pause_repository(repository_id):
    repository, error = find_repository_or_404(repository_id)
    if error:
        return error
    db.set_repository_paused(repository["id"], True)
    return "", 204


@app.post("/api/repositories/<int:repository_id>/resume")
def resume_repository(repository_id):
    repository, error = find_repository_or_404(repository_id)
    if error:
        return error
    db.set_repository_paused(repository["id"], False)
    poller.poll_in_background(repository["id"])
    return "", 204


@app.get("/api/reviews/<int:review_id>")
def get_review(review_id):
    review = db.get_review(review_id, include_files=True)
    if review is None:
        return error_response("The review does not exist.", 404)
    return jsonify(review)


@app.post("/api/reviews/<int:review_id>/retry")
def retry_review(review_id):
    if db.get_review(review_id) is None:
        return error_response("The review does not exist.", 404)
    if not db.retry_review(review_id):
        return error_response("Only a failed review can run again.", 409)
    worker.wake()
    return "", 204


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    db.init_db()
    worker.start()
    poller.start()
    app.run(port=PORT)
