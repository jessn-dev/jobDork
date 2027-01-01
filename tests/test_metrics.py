"""
The Dashboard's numbers: runs and errors, model-call percentiles, the
hallucination rate and its coverage, feedback, and the per-day split.

    python tests/test_metrics.py
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobdork.core.config import Config
from jobdork.db.store import Store
from jobdork.web import api


def _day(ago: int, clock: str = "10:00:00") -> str:
    return time.strftime("%Y-%m-%d", time.localtime(time.time() - ago * 86400)) + "T" + clock


def _seed(tmp: str) -> Config:
    cfg = Config(titles_include=["x"], db_path=str(Path(tmp) / "t.db"))
    with Store(cfg.db_path) as store:
        c = store.conn
        for job, state, ago in (("scan", "done", 0), ("checking postings", "done", 0),
                                ("judge", "failed", 1), ("letter", "done", 1),
                                ("rescreen", "stopped", 3), ("scan", "done", 40)):
            c.execute("INSERT INTO activity(job, origin, pid, started_at, heartbeat_at, "
                      "finished_at, state) VALUES(?, 'terminal', 1, ?, ?, ?, ?)",
                      (job, _day(ago), _day(ago), _day(ago), state))
        for i, seconds in enumerate((1.0, 2.0, 3.0, 4.0, 10.0)):
            c.execute("INSERT INTO llm_calls(at, activity_id, model, purpose, seconds, ok) "
                      "VALUES(?, 1, 'm', 'judge', ?, ?)", (_day(0), seconds, int(i != 4)))
        c.execute("INSERT INTO llm_calls(at, activity_id, model, purpose, seconds, ok) "
                  "VALUES(?, 1, 'm', 'judge', 99, 1)", (_day(40),))
        for kind, claims, bad, checked, fb, ago in (
                ("judge", 10, 1, 1, 1, 0), ("cover_letter", 20, 4, 1, -1, 1),
                ("draft", 0, 0, 0, 1, 1), ("page_read", 1, 0, 1, None, 0),
                ("judge", 50, 50, 1, None, 40)):
            c.execute("INSERT INTO ai_outputs(kind, created_at, claims, unsupported, "
                      "checked, feedback) VALUES(?,?,?,?,?,?)",
                      (kind, _day(ago), claims, bad, checked, fb))
        c.commit()
    return cfg


def test_the_numbers_count_only_the_period_asked_for():
    with tempfile.TemporaryDirectory() as tmp:
        m = api.metrics(_seed(tmp), 7)
    assert m["runs"]["total"] == 5 and m["runs"]["errored"] == 2
    assert m["runs"]["by_state"] == {"failed": 1, "died": 0, "stopped": 1}
    assert abs(m["runs"]["error_rate"] - 0.4) < 1e-9
    calls = m["ai_calls"]
    assert (calls["total"], calls["failed"], calls["p50"], calls["p95"]) == (5, 1, 3.0, 10.0)
    h = m["hallucination"]
    assert (h["outputs"], h["checked"], h["claims"], h["unsupported"]) == (4, 3, 31, 5)
    assert abs(h["rate"] - 5 / 31) < 1e-9 and abs(h["coverage"] - 0.75) < 1e-9
    assert [k["label"] for k in h["by_kind"]] == ["verdicts", "page reads",
                                                  "cover letters", "Claude drafts"]
    assert m["feedback"] == {"up": 2, "down": 1, "approval": 2 / 3}


def test_every_day_is_present_and_runs_are_grouped_by_tool():
    with tempfile.TemporaryDirectory() as tmp:
        m = api.metrics(_seed(tmp), 7)
    assert len(m["per_day"]) == 7
    today, yesterday = m["per_day"][-1], m["per_day"][-2]
    assert today["runs"]["scan"] == 1 and today["runs"]["check"] == 1
    assert yesterday["runs"]["AI judging"] == 1 and yesterday["runs"]["AI writing"] == 1
    assert m["per_day"][-4]["runs"]["other"] == 1
    assert (today["up"], yesterday["up"], yesterday["down"]) == (1, 1, 1)


def test_claims_are_split_by_day_and_kind_and_unchecked_days_have_none():
    """What the hallucination chart plots: a gap is not a rate of 0."""
    with tempfile.TemporaryDirectory() as tmp:
        m = api.metrics(_seed(tmp), 7)
    today, yesterday = m["per_day"][-1]["claims"], m["per_day"][-2]["claims"]
    assert today == {"judge": {"claims": 10, "unsupported": 1},
                     "page_read": {"claims": 1, "unsupported": 0}}
    assert yesterday == {"cover_letter": {"claims": 20, "unsupported": 4}}  # draft unchecked
    assert m["per_day"][-3]["claims"] == {}
    assert [k["kind"] for k in m["kinds"]][:2] == ["judge", "page_read"]


def test_claims_are_split_by_model_in_the_order_models_were_first_used():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _seed(tmp)
        with Store(cfg.db_path) as store:
            for i, model in enumerate(["B", "A", "B"] + [f"M{j}" for j in range(6)]):
                store.conn.execute(
                    "INSERT INTO ai_outputs(kind, model, created_at, claims, unsupported, "
                    "checked) VALUES('judge', ?, ?, 4, 1, 1)", (model, _day(0, f"0{i % 10}:30:00")))
            store.conn.commit()
        m = api.metrics(cfg, 7)
    labels = [x["label"] for x in m["models"]]
    assert labels[:3] == ["unknown model", "B", "A"]       # seeded rows had no model
    assert len(labels) == api.MAX_MODELS and labels[-1] == "other models"
    today = m["per_day"][-1]["claims_by_model"]
    assert today["B"] == {"claims": 8, "unsupported": 2}
    assert today["other models"]["claims"] > 0


def test_ninety_days_reaches_back_and_other_periods_are_refused():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _seed(tmp)
        m = api.metrics(cfg, 90)
        assert m["runs"]["total"] == 6 and m["ai_calls"]["p95"] == 99
        for bad in (0, 14, "x"):
            try:
                api.metrics(cfg, bad)
            except api.ApiError:
                continue
            raise AssertionError(f"{bad!r} days should be refused")


def test_an_empty_database_gives_empty_numbers_not_errors():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Config(titles_include=["x"], db_path=str(Path(tmp) / "t.db"))
        m = api.metrics(cfg, 30)
    assert m["runs"]["error_rate"] is None and m["ai_calls"]["p50"] is None
    assert m["hallucination"]["rate"] is None and m["feedback"]["approval"] is None
    assert len(m["per_day"]) == 30



def test_usage_is_counted_per_day_and_model_with_failures_by_kind():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _seed(tmp)
        with Store(cfg.db_path) as store:
            for model, ok, tin, tout, error, ago in (
                    ("Gemini · flash", 1, 100, 20, "", 0),
                    ("Gemini · flash", 0, 0, 0, "rate_limited", 0),
                    ("Gemini · flash", 0, 0, 0, "rate_limited", 1),
                    ("Ollama · gemma", 1, 900, 50, "", 1),
                    ("Ollama · gemma", 0, 0, 0, "unreachable", 1),
                    ("Ollama · gemma", 1, 5, 5, "", 40)):
                store.conn.execute(
                    "INSERT INTO llm_calls(at, model, purpose, seconds, ok, input_tokens, "
                    "output_tokens, error) VALUES(?,?,'judge',1,?,?,?,?)",
                    (_day(ago, "11:00:00"), model, ok, tin, tout, error))
            store.conn.commit()
        m = api.metrics(cfg, 7)
    u = m["usage"]
    # In the order first called, over all time: 'm' from _seed, then the
    # Ollama call 40 days ago, so each keeps its colour whatever the period.
    assert [(x["label"], x["provider"], x["ink"]) for x in u["models"]] == [
        ("m", "", 0), ("Ollama · gemma", "Ollama", 1), ("Gemini · flash", "Gemini", 2)]
    # The seeded calls' one failure has no kind: it was made before kinds were.
    assert u["error_kinds"] == ["rate_limited", "unreachable", "unrecorded"]
    today, yesterday = m["per_day"][-1]["usage"], m["per_day"][-2]["usage"]
    assert today["Gemini · flash"] == {"requests": 2, "failed": 1, "input": 100,
                                       "output": 20, "errors": {"rate_limited": 1}}
    assert yesterday["Ollama · gemma"]["errors"] == {"unreachable": 1}
    assert yesterday["Ollama · gemma"]["input"] == 900
    # 40 days ago is outside the period.
    assert sum(d["usage"].get("Ollama · gemma", {}).get("requests", 0)
               for d in m["per_day"]) == 2
    assert u["tokens_since"] == _day(40)[:10]

def test_each_writer_and_checker_pair_has_its_own_rate():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = _seed(tmp)
        with Store(cfg.db_path) as store:
            for model, checker, claims, bad, checked in (
                    ("gemma", "qwen", 40, 1, 1), ("gemma", "qwen", 60, 1, 1),
                    ("gpt-oss", "qwen", 20, 5, 1), ("gpt-oss", "", 0, 0, 0)):
                store.conn.execute(
                    "INSERT INTO ai_outputs(kind, model, created_at, claims, unsupported, "
                    "checked, guard_json) VALUES('judge', ?, ?, ?, ?, ?, json_object('model', ?))",
                    (model, _day(0), claims, bad, checked, checker))
            store.conn.commit()
        h = api.metrics(cfg, 7)["hallucination"]
    first = h["pairs"][0]
    assert (first["model"], first["checker"], first["outputs"], first["rate"]) == (
        "gemma", "qwen", 2, 0.02)
    # lambda: the stand-in's own line, found by its name.
    other = next(filter(lambda p: p["model"] == "gpt-oss", h["pairs"]))
    assert (other["claims"], other["rate"]) == (20, 0.25)
    assert {"model": "gpt-oss", "outputs": 1} in h["unchecked"]
    assert sum(p["claims"] for p in h["pairs"]) == h["claims"]
    assert h["notes"] == []


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failures = 0
    for name, fn in tests:
        try:
            fn()
            print(f"ok   {name}")
        except BaseException as exc:            # SystemExit must not end the run
            failures += 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"{len(tests) - failures}/{len(tests)} passed")
    raise SystemExit(1 if failures else 0)
