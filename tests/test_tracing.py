"""Langfuse tracing (finsight/tracing.py) against a fake client: no network, no keys."""

from __future__ import annotations

import pytest

from finsight import llm, tracing
from finsight.agents import graph as gr
from test_agents import _d, fakes  # noqa: F401  (fixture)


class Obs:
    def __init__(self, name, as_type, **kw):
        self.name, self.as_type, self.kw = name, as_type, kw
        self.updates, self.children, self.ended = [], [], False
        self.trace_id = "t1"

    def start_observation(self, *, name, as_type, **kw):
        o = Obs(name, as_type, **kw)
        self.children.append(o)
        return o

    def update(self, **kw):
        self.updates.append(kw)

    def end(self):
        self.ended = True

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()


class FakeClient:
    def __init__(self):
        self.roots = []

    def start_observation(self, *, name, as_type, **kw):
        o = Obs(name, as_type, **kw)
        self.roots.append(o)
        return o

    def flush(self):
        pass


@pytest.fixture()
def fake_client(monkeypatch):
    c = FakeClient()
    monkeypatch.setattr(tracing, "_client", c)
    monkeypatch.setattr(tracing, "_checked", True)
    return c


def test_off_without_keys_is_a_no_op(monkeypatch):
    monkeypatch.setenv("FINSIGHT_TRACING", "1")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.setattr(tracing, "get_settings", lambda: None)      # do not reload .env
    tracing.reset()
    try:
        assert tracing.client() is None
        with tracing.trace("answer-question") as root:
            assert root is None
            with tracing.step(root, "plan-question") as s:
                assert s is None
                with tracing.generation(provider="p", model="m", system="s", prompt="q") as g:
                    g.done("x", {"input": 1})
    finally:
        tracing.reset()


def test_llm_calls_become_generations_with_usage_and_cache_hits_cost_nothing(fake_client, monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "CACHE", tmp_path)
    monkeypatch.setattr(llm, "_call", lambda *a: ("hello", {"input": 12, "output": 3}))
    with tracing.trace("answer-question", input="q", session_id="s1", tags=["cli"]) as root:
        with tracing.step(root, "write-answer", "agent"):
            llm.complete_text("sys", "prompt", provider="ollama", model="m")
            llm.complete_text("sys", "prompt", provider="ollama", model="m")       # served from the cache
        root.update(output="done")
    r = fake_client.roots[0]
    assert r.as_type == "agent" and r.ended and r.updates[-1] == {"output": "done"}
    step = r.children[0]
    assert (step.name, step.as_type, step.ended) == ("write-answer", "agent", True)
    live, hit = step.children
    assert live.as_type == "generation" and live.name == "write-answer-llm" and live.kw["model"] == "m"
    assert live.updates[-1] == {"output": "hello", "usage_details": {"input": 12, "output": 3}} and live.ended
    assert hit.kw["metadata"]["cached"] and hit.kw["cost_details"] == {"total": 0.0}
    assert "usage_details" not in hit.updates[-1]


def test_an_llm_call_outside_a_traced_step_records_nothing(fake_client, monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "CACHE", tmp_path)
    monkeypatch.setattr(llm, "_call", lambda *a: ("hello", {}))
    llm.complete_text("sys", "prompt", provider="ollama", model="m")
    assert fake_client.roots == []


def test_a_failing_step_is_marked_as_an_error_and_still_ended(fake_client):
    with pytest.raises(ValueError):
        with tracing.trace("answer-question") as root:
            with tracing.step(root, "quant-sql", "tool"):
                raise ValueError("boom")
    r = fake_client.roots[0]
    s = r.children[0]
    assert s.ended and r.ended and s.updates[-1]["level"] == "ERROR" and "boom" in s.updates[-1]["status_message"]


def test_a_tracing_failure_never_breaks_the_answer(monkeypatch):
    class Broken(FakeClient):
        def start_observation(self, **kw):
            raise RuntimeError("langfuse down")
    monkeypatch.setattr(tracing, "_client", Broken())
    monkeypatch.setattr(tracing, "_checked", True)
    with tracing.trace("answer-question") as root:
        assert root is None


def test_one_trace_per_question_with_a_step_per_node(conn, fakes, fake_client):  # noqa: F811
    fakes["drafts"] = [_d("TCS revenue was ₹2,699 crore [Q1]."), _d("TCS revenue was ₹2,670 crore [Q1].")]
    final = gr.ask(conn, "What was TCS's revenue in FY2026?", use_llm_router=False, session_id="web-1", source="api")
    (root,) = fake_client.roots
    assert root.name == "answer-question" and root.as_type == "agent" and root.ended
    assert root.kw["input"]["question"] == "What was TCS's revenue in FY2026?"
    out = root.updates[-1]
    assert out["output"]["status"] == final.status and out["metadata"]["answer_id"] == final.answer_id
    names = [(c.name, c.as_type) for c in root.children]
    assert names[0] == ("plan-question", "chain")
    assert {("quant-sql", "tool"), ("quant-ratios", "tool")} & set(names)
    assert [n for n in names if n[0] in ("write-answer", "verify-draft")] == [
        ("write-answer", "agent"), ("verify-draft", "guardrail"), ("write-answer", "agent"), ("verify-draft", "guardrail")]
    first_verdict = next(c for c in root.children if c.name == "verify-draft")
    assert first_verdict.updates[-1]["level"] == "WARNING" and not first_verdict.updates[-1]["output"]["ok"]
    assert all(o.ended for o in root.walk())
