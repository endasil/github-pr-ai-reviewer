from types import SimpleNamespace

import reviewer

TOOL_CALLS_PER_ANSWER = 4


class FakeCompletions:
    def __init__(self):
        self.call_count = 0

    def create(self, **kwargs):
        self.call_count += 1
        tool_calls = [
            SimpleNamespace(
                id=f"call-{self.call_count}-{index}",
                function=SimpleNamespace(name="search_code", arguments='{"text": "start_server"}'),
            )
            for index in range(TOOL_CALLS_PER_ANSWER)
        ]
        message = SimpleNamespace(content="", tool_calls=tool_calls)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=SimpleNamespace(total_tokens=10))


class FakeTools:
    def __init__(self):
        self.run_count = 0

    def run(self, name, arguments_json):
        self.run_count += 1
        return "README.md:1:calls start_server here"


def test_tool_calls_stop_at_the_limit_when_the_model_never_stops_asking(monkeypatch):
    completions = FakeCompletions()
    monkeypatch.setattr(reviewer, "client", SimpleNamespace(chat=SimpleNamespace(completions=completions)))
    tools = FakeTools()
    messages = []

    reviewer._run_tool_calls(messages, tools)

    assert tools.run_count == reviewer.MAX_TOOL_CALLS
    tool_results = [message for message in messages if message["role"] == "tool"]
    # Each tool call in an answer needs a result, also the calls after the limit.
    assert len(tool_results) == completions.call_count * TOOL_CALLS_PER_ANSWER
    assert tool_results[-1]["content"] == reviewer.TOOL_LIMIT_RESULT
