"""An answer that was cut off is asked again with more room; an unreadable one gets the repair request."""
from types import SimpleNamespace

from backend.app.qualify.llm import QualifyLLM


class _Gateway:
    def __init__(self, *answers):
        self.answers, self.seen, self.calls = list(answers), [], []

    def chat(self, *, messages, max_tokens, **k):
        self.seen.append((len(messages), max_tokens))
        content, finish = self.answers.pop(0)
        return SimpleNamespace(content=content, finish_reason=finish)


def _ask(*answers, limit=8000):
    gate = _Gateway(*answers)
    return QualifyLLM(gateway=gate).json_call("judge", "s", "u", max_tokens=limit), gate.seen


def test_a_cut_answer_gets_more_room():
    assert _ask(('{"a": [1, 2', "length"), ('{"a": [1, 2]}', "stop")) == ({"a": [1, 2]}, [(2, 8000), (2, 16000)])
    assert _ask(('{"a"', "length"), ('{"a"', "length"), limit=12000)[1] == [(2, 12000), (2, 16000)]


def test_an_unreadable_answer_is_repaired_as_before():
    assert _ask(("sorry", "stop"), ('{"a": 1}', "stop")) == ({"a": 1}, [(2, 8000), (4, 8000)])
