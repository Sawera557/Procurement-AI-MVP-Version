"""Reading a long specification: sections are read at the same time, nothing is lost, and a failed section still yields requirements."""
import threading
import time

from app import llm
from app.services import req_verify, requirements

SPEC = "\n".join(f"{i}. Section {i}\n" + "\n".join(f"The unit shall deliver {i}{j} m3/h at {i}{j} bar." for j in range(1, 40)) for i in range(1, 9))


def test_split_sections_cuts_at_headings_and_keeps_everything():
    parts = requirements.split_sections(SPEC, size=3000)
    assert len(parts) >= 4
    assert "\n".join(parts) == SPEC  # no text lost or duplicated
    assert all(p.lstrip().startswith(("1.", "2.", "3.", "4.", "5.", "6.", "7.", "8.")) or p.startswith("The unit") for p in parts)
    assert requirements.split_sections("short text") == ["short text"]  # small documents stay a single call


def test_sections_are_read_concurrently(monkeypatch):
    active, peak, lock = 0, 0, threading.Lock()

    def fake(system, prompt, *a, **k):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.3)
        with lock:
            active -= 1
        return {"requirements": [{"text": f"Req from {len(prompt)}", "category": "technical"}]}

    monkeypatch.setattr(llm, "complete_json", fake)
    monkeypatch.setattr(requirements, "CHUNK_CHARS", 3000)
    t0 = time.perf_counter()
    items = requirements.llm_extract(SPEC)
    took = time.perf_counter() - t0
    assert peak >= 3 and len(items) == len(requirements.split_sections(SPEC, 3000))
    assert took < 0.3 * len(items)  # side by side, not one after another


def test_a_section_no_model_can_read_falls_back_to_the_rules(monkeypatch):
    calls = {"n": 0}

    def flaky(system, prompt, *a, **k):
        calls["n"] += 1
        return None if "Section 2" in prompt else {"requirements": [{"text": "From the model", "category": "technical"}]}

    monkeypatch.setattr(llm, "complete_json", flaky)
    monkeypatch.setattr(requirements, "CHUNK_CHARS", 3000)
    items = requirements.llm_extract(SPEC)
    texts = [i["text"] for i in items]
    assert "From the model" in texts and any("shall deliver" in t for t in texts)  # the rule reader covered the failed section
    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: None)
    assert requirements.llm_extract(SPEC) is None  # every section failed: the caller uses its other fallbacks


def test_long_lists_are_reviewed_in_parallel_batches_and_only_one_asks_for_missing(monkeypatch):
    seen = []

    def fake(system, prompt, *a, **k):
        seen.append(("Return an empty \"missing\" list" in prompt, prompt.count('"id"')))
        ids = [int(x) for x in __import__("re").findall(r'"id": (\d+)', prompt.split("EXTRACTED:")[1].split("DOCUMENT:")[0])]
        return {"verdicts": [{"id": i, "status": "correct", "evidence": "The unit shall deliver 11 m3/h"} for i in ids], "missing": []}

    monkeypatch.setattr(llm, "complete_json", fake)
    monkeypatch.setattr(llm, "available", lambda: True)
    items = [{"label": "L", "value": "1", "unit": "m3/h", "operator": ">=", "priority": "mandatory", "text": f"The unit shall deliver {i} m3/h"} for i in range(50)]
    rep = req_verify.llm_review(SPEC, items)
    assert len(seen) == 3 and sum(1 for no_missing, _ in seen if not no_missing) == 1  # 50 items -> 3 batches; one may add missing items
    assert rep["status"] == "done" and rep["confirmed"] + rep.get("unverified", 0) + rep["corrected"] + rep["disputed"] == 50


def test_a_hanging_model_cannot_hold_extraction_beyond_the_time_box(monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "read_budget_seconds", 1)
    monkeypatch.setattr(requirements, "CHUNK_CHARS", 3000)

    def slow_or_fast(system, prompt, *a, **k):
        if "Section 3" in prompt:
            time.sleep(5)  # this section's models never answer in time
        return {"requirements": [{"text": "From the model", "category": "technical"}]}

    monkeypatch.setattr(llm, "complete_json", slow_or_fast)
    t0 = time.perf_counter()
    items = requirements.llm_extract(SPEC)
    assert time.perf_counter() - t0 < 3
    texts = [i["text"] for i in items]
    assert "From the model" in texts and any("shall deliver 3" in t for t in texts)  # the slow section was read by the rules


def test_review_time_box_returns_early_and_late_answers_change_nothing(monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "review_budget_seconds", 1)

    def slow(system, prompt, *a, **k):
        time.sleep(3)
        return {"verdicts": [{"id": 0, "status": "incorrect", "evidence": "The unit shall deliver 11 m3/h", "fix": {"value": "999"}, "reason": "x"}], "missing": []}

    monkeypatch.setattr(llm, "complete_json", slow)
    monkeypatch.setattr(llm, "available", lambda: True)
    items = [{"label": "L", "value": "1", "unit": "m3/h", "operator": ">=", "priority": "mandatory", "text": f"The unit shall deliver {i} m3/h"} for i in range(40)]
    t0 = time.perf_counter()
    rep = req_verify.llm_review(SPEC, items)
    assert time.perf_counter() - t0 < 2.5 and rep["status"] == "timeout"
    time.sleep(3.5)  # the abandoned model calls finish now
    assert all(i["value"] == "1" for i in items)  # and must not rewrite requirements that were already handed on
