import base64
import os
import subprocess
from pathlib import Path

CLONES_DIR = os.environ.get("CLONES_DIR") or str(Path(__file__).parent / "clones")
GIT_TIMEOUT_SECONDS = 600


class GitError(Exception):
    pass


class RepositoryCheckouts:
    def __init__(self, token):
        credentials = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        # Git reads the GIT_CONFIG_* variables as extra config.
        self._git_env = {
            **os.environ,
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {credentials}",
            "GIT_TERMINAL_PROMPT": "0",
        }

    def _git(self, *args, cwd=None):
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            env=self._git_env,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            raise GitError(f"git {args[0]} failed: {result.stderr.strip()}")

    # Returns the folder that contains the files of the commit head_sha.
    def check_out(self, owner, name, pr_number, head_sha):
        folder = Path(CLONES_DIR) / owner / name
        if not (folder / ".git").is_dir():
            folder.parent.mkdir(parents=True, exist_ok=True)
            self._git("clone", "--no-checkout", f"https://github.com/{owner}/{name}.git", str(folder))
        self._git("fetch", "origin", f"pull/{pr_number}/head", cwd=folder)
        self._git("checkout", "--force", "--detach", head_sha, cwd=folder)
        return folder
