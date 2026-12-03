import json
import subprocess
from pathlib import Path

MAX_READ_LINES = 200
MAX_SEARCH_MATCHES = 50
MAX_SEARCH_LINE_CHARACTERS = 300
GIT_GREP_NO_MATCH_EXIT_CODE = 1

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": f"Returns lines of a file in the repository, with line numbers. Returns at most {MAX_READ_LINES} lines per call.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path from the repository root, for example src/app.py."},
                    "start_line": {"type": "integer", "description": "First line to return. Line 1 is the first line."},
                    "end_line": {"type": "integer", "description": "Last line to return."},
                },
                "required": ["path", "start_line", "end_line"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_code",
            "description": f"Searches all files in the repository for the exact text. Returns at most {MAX_SEARCH_MATCHES} matching lines as path:line:text.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "description": "The text to search for, for example a function name."}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "Lists the files and folders in a folder of the repository. Folder names end with /.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": 'Path from the repository root. Use "" for the root.'}},
                "required": ["path"],
            },
        },
    },
]


# An error in the arguments from the model. The model gets the message as the tool result.
class ToolInputError(Exception):
    pass


class RepositoryTools:
    def __init__(self, root):
        self._root = Path(root).resolve()

    # Returns the tool result as text for the model.
    def run(self, name, arguments_json):
        try:
            arguments = json.loads(arguments_json)
            if name == "read_file":
                return self._read_file(arguments["path"], arguments["start_line"], arguments["end_line"])
            if name == "search_code":
                return self._search_code(arguments["text"])
            if name == "list_directory":
                return self._list_directory(arguments["path"])
            return f"There is no tool with the name {name}."
        except (KeyError, TypeError, ValueError) as error:
            return f"The arguments are not valid for {name}: {error}"
        except ToolInputError as error:
            return str(error)

    def _resolve(self, path):
        candidate = (self._root / path).resolve()
        if not candidate.is_relative_to(self._root) or ".git" in candidate.relative_to(self._root).parts:
            raise ToolInputError(f"The path {path} is not inside the repository.")
        return candidate

    def _read_file(self, path, start_line, end_line):
        file_path = self._resolve(path)
        if not file_path.is_file():
            raise ToolInputError(f"There is no file at {path}.")

        lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, int(start_line))
        if start > len(lines):
            raise ToolInputError(f"{path} has only {len(lines)} lines.")
        end = min(len(lines), int(end_line), start + MAX_READ_LINES - 1)

        numbered = [f"{number}: {lines[number - 1]}" for number in range(start, end + 1)]
        return f"{path} has {len(lines)} lines. Lines {start}-{end}:\n" + "\n".join(numbered)

    def _search_code(self, text):
        if not text:
            raise ToolInputError("The search text is empty.")

        result = subprocess.run(
            ["git", "grep", "--line-number", "-I", "--fixed-strings", "--no-color", "-e", text],
            cwd=self._root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode == GIT_GREP_NO_MATCH_EXIT_CODE:
            return f"No file contains {text}."
        if result.returncode != 0:
            raise RuntimeError(f"git grep failed: {result.stderr.strip()}")

        matches = result.stdout.splitlines()
        shown = [match[:MAX_SEARCH_LINE_CHARACTERS] for match in matches[:MAX_SEARCH_MATCHES]]
        if len(matches) > MAX_SEARCH_MATCHES:
            shown.append(f"({len(matches) - MAX_SEARCH_MATCHES} more matches are not shown.)")
        return "\n".join(shown)

    def _list_directory(self, path):
        folder = self._resolve(path)
        if not folder.is_dir():
            raise ToolInputError(f"There is no folder at {path}.")

        entries = sorted(folder.iterdir(), key=lambda entry: (not entry.is_dir(), entry.name))
        names = [entry.name + "/" if entry.is_dir() else entry.name for entry in entries if entry.name != ".git"]
        return "\n".join(names) or f"The folder {path} is empty."
