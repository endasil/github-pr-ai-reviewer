import json
import os
import re

from openai import OpenAI

from repo_tools import TOOL_DEFINITIONS

PROVIDER_SETTINGS = {
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "model": "google/gemini-4-argon"},
    "ollama": {"base_url": "http://localhost:11434/v1", "model": "qwen3-coder:30b"},
}

LLM_PROVIDER = os.environ.get("LLM_PROVIDER") or "ollama"
if LLM_PROVIDER not in PROVIDER_SETTINGS:
    raise RuntimeError(f"LLM_PROVIDER is '{LLM_PROVIDER}', but it needs to be one of: {', '.join(PROVIDER_SETTINGS)}.")

LLM_BASE_URL = os.environ.get("LLM_BASE_URL") or PROVIDER_SETTINGS[LLM_PROVIDER]["base_url"]
LLM_MODEL = os.environ.get("LLM_MODEL") or PROVIDER_SETTINGS[LLM_PROVIDER]["model"]

if LLM_PROVIDER == "openrouter" and not os.environ.get("LLM_API_KEY"):
    raise RuntimeError("LLM_API_KEY needs to be set when LLM_PROVIDER is openrouter.")

client = OpenAI(
    base_url=LLM_BASE_URL,
    # Ollama ignores the key, but the openai package requires a value.
    api_key=os.environ.get("LLM_API_KEY") or "N/A",
)

MAX_FILE_CHARACTERS = 20_000
MAX_TOOL_CALLS = 15
TEMPERATURE = 0.2
SEVERITIES = ["high", "medium", "low"]

FILE_REVIEW_JSON_SCHEMA = {
    "name": "file_review",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "comments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "line": {"type": "integer"},
                        "end_line": {"type": "integer"},
                        "severity": {"type": "string", "enum": SEVERITIES},
                        "category": {"type": "string"},
                        "title": {"type": "string"},
                        "suggestion": {"type": "string"},
                        "original_code": {"type": "string"},
                        "replacement_code": {"type": "string"},
                    },
                    "required": [
                        "line",
                        "end_line",
                        "severity",
                        "category",
                        "title",
                        "suggestion",
                        "original_code",
                        "replacement_code",
                    ],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["summary", "comments"],
        "additionalProperties": False,
    },
}

SUMMARY_JSON_SCHEMA = {
    "name": "pull_request_summary",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {"summary": {"type": "string"}},
        "required": ["summary"],
        "additionalProperties": False,
    },
}

FILE_REVIEW_SYSTEM_PROMPT = " ".join([
    "You are an experienced code reviewer. You review one file from a pull request.",
    "You also get the pull request description and the diffs of all changed files.",
    "You can call tools that read and search the repository at the commit of the pull request.",
    "Use them when you need code that the marked lines call, or code that calls the changed code.",
    "The full file is already in this message. Do not use read_file on it.",
    "Each line of the file starts with its line number.",
    "A + after the line number marks a line that the pull request added or changed.",
    "Comment only on problems in the marked lines, or on problems that the marked lines cause.",
    "Look at security, performance, readability, bugs and architecture.",
    'Do not invent problems. If there are no real problems, "comments" must be an empty list ([]).',
    'Always give the exact start line ("line") and end line ("end_line") from the line numbers.',
    'If the problem has a concrete, simple fix: put the lines from line to end_line in "original_code" '
    '(without line numbers, with the exact indentation) and the finished code that replaces those lines in "replacement_code".',
    '"replacement_code" must keep the indentation of the file on every line, also on the first line.',
    'If the problem cannot be fixed by replacing those lines: set "original_code" and "replacement_code" to empty strings ("").',
    '"summary" is one or two sentences about this file.',
    "Write all texts in English.",
])

FILE_REVIEW_ANSWER_PROMPT = "Write your review of the file now. Answer only with JSON that follows the schema."
TOOL_LIMIT_RESULT = f"The tool did not run. The limit of {MAX_TOOL_CALLS} tool calls for this file is reached."

SUMMARY_SYSTEM_PROMPT = " ".join([
    "You write the summary of a code review of a pull request.",
    "You get the summary and the comments of each reviewed file.",
    "Write two to four sentences about the most important findings.",
    "Write in English.",
    "Answer only with JSON that follows the schema.",
])


class ModelAnswerError(Exception):
    pass


def split_lines(code):
    return re.split(r"\r?\n", code)


def strip_code_fence(text):
    cleaned = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.IGNORECASE)
    return re.sub(r"\s*```$", "", cleaned)


def to_integer(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


# Returns (start, end), both inside 1..line_count, with end never before start.
def clamp_line_range(line, end_line, line_count):
    start = 1
    line_number = to_integer(line)
    if line_number is not None:
        start = max(1, min(line_count, line_number))

    end = start
    end_line_number = to_integer(end_line)
    if end_line_number is not None:
        end = max(start, min(line_count, end_line_number))

    return start, end


def number_lines(content, added_lines):
    numbered = []
    for number, line in enumerate(split_lines(content), start=1):
        marker = "+" if number in added_lines else " "
        numbered.append(f"{number} {marker} {line}")
    return "\n".join(numbered)


def _request_completion(messages, json_schema):
    completion = client.chat.completions.create(
        model=LLM_MODEL,
        temperature=TEMPERATURE,
        response_format={"type": "json_schema", "json_schema": json_schema},
        messages=messages,
    )
    return completion.choices[0].message.content or "", completion.usage.total_tokens


def _assistant_message(message):
    assistant_message = {"role": "assistant", "content": message.content or ""}
    if message.tool_calls:
        assistant_message["tool_calls"] = [
            {
                "id": tool_call.id,
                "type": "function",
                "function": {"name": tool_call.function.name, "arguments": tool_call.function.arguments},
            }
            for tool_call in message.tool_calls
        ]
    return assistant_message


# Lets the model call the repository tools until it answers without a tool call. Adds each step to messages.
# Returns the tokens.
def _run_tool_calls(messages, repository_tools):
    tokens = 0
    tool_call_count = 0
    while tool_call_count < MAX_TOOL_CALLS:
        completion = client.chat.completions.create(
            model=LLM_MODEL,
            temperature=TEMPERATURE,
            tools=TOOL_DEFINITIONS,
            messages=messages,
        )
        tokens += completion.usage.total_tokens
        message = completion.choices[0].message
        messages.append(_assistant_message(message))
        if not message.tool_calls:
            return tokens

        for tool_call in message.tool_calls:
            result = TOOL_LIMIT_RESULT
            if tool_call_count < MAX_TOOL_CALLS:
                result = repository_tools.run(tool_call.function.name, tool_call.function.arguments)
            tool_call_count += 1
            messages.append({"role": "tool", "tool_call_id": tool_call.id, "content": result})
    return tokens


def _text_or(value, default):
    if isinstance(value, str):
        return value
    return default


def _normalize_comment(comment, lines):
    start_line, end_line = clamp_line_range(comment.get("line"), comment.get("end_line"), len(lines))
    original_code = comment.get("original_code")
    if not isinstance(original_code, str):
        original_code = "\n".join(lines[start_line - 1:end_line])
    severity = comment.get("severity")
    if severity not in SEVERITIES:
        severity = "low"
    return {
        "line": start_line,
        "end_line": end_line,
        "severity": severity,
        "category": _text_or(comment.get("category"), "General"),
        "title": _text_or(comment.get("title"), "Comment"),
        "suggestion": _text_or(comment.get("suggestion"), ""),
        "original_code": original_code,
        "replacement_code": _text_or(comment.get("replacement_code"), ""),
    }


# Returns ({"summary", "comments"}, tokens). Raises ModelAnswerError when the answer is not the JSON the schema asks for.
def review_file(pull_request_context, filename, content, added_lines, repository_tools):
    lines = split_lines(content)
    messages = [
        {"role": "system", "content": FILE_REVIEW_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"{pull_request_context}\n\nFile to review: {filename}\n\n{number_lines(content, added_lines)}",
        },
    ]
    tool_tokens = _run_tool_calls(messages, repository_tools)
    messages.append({"role": "user", "content": FILE_REVIEW_ANSWER_PROMPT})
    raw_content, answer_tokens = _request_completion(messages, FILE_REVIEW_JSON_SCHEMA)
    tokens = tool_tokens + answer_tokens

    try:
        parsed = json.loads(strip_code_fence(raw_content))
    except json.JSONDecodeError as error:
        raise ModelAnswerError("The model answer was not valid JSON, so the tool did not review this file.") from error
    if not isinstance(parsed, dict) or not isinstance(parsed.get("comments"), list):
        raise ModelAnswerError("The model answer had no list of comments, so the tool did not review this file.")

    comments = [_normalize_comment(comment, lines) for comment in parsed["comments"] if isinstance(comment, dict)]
    return {"summary": _text_or(parsed.get("summary"), ""), "comments": comments}, tokens


# Returns (summary, tokens).
def summarize_pull_request(pull_request_title, reviewed_files):
    if not reviewed_files:
        return "The tool reviewed no files in this pull request.", 0

    file_sections = []
    for reviewed_file in reviewed_files:
        comment_lines = [
            f"- [{comment['severity']}] {comment['title']} (lines {comment['line']}-{comment['end_line']})"
            for comment in reviewed_file["comments"]
        ]
        file_sections.append(
            f"File: {reviewed_file['filename']}\nSummary: {reviewed_file['summary']}\nComments:\n"
            + ("\n".join(comment_lines) or "(none)")
        )
    user_prompt = f"Pull request: {pull_request_title}\n\n" + "\n\n".join(file_sections)
    messages = [
        {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    raw_content, tokens = _request_completion(messages, SUMMARY_JSON_SCHEMA)

    try:
        parsed = json.loads(strip_code_fence(raw_content))
    except json.JSONDecodeError:
        # The model wrote plain text, which is still its summary.
        return raw_content, tokens
    if isinstance(parsed, dict) and isinstance(parsed.get("summary"), str):
        return parsed["summary"], tokens
    return raw_content, tokens
