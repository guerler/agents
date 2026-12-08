"""A run the bench's Galaxy could not fully serve is the environment's failure: never the model's, never scored."""

from bench import run as bench

CASE = {"id": "plain", "dataset": "data", "request": "Show it.", "intent": []}
SAVED = {"settings": {}, "tracks": []}


def checker(unserved):
    def check(config):
        return {"saved": SAVED, "refusal": None, "unserved": unserved}

    return check


def test_a_config_checked_without_a_request_it_needed_is_not_passed_and_names_the_request():
    served = bench.grade(CASE, {"settings": {}}, checker([]), [])
    unserved = bench.grade(CASE, {"settings": {}}, checker(["GET /api/jobs"]), [])
    assert served["passed"] and served["environment"] == []
    assert not unserved["passed"] and unserved["environment"] == ["GET /api/jobs"]


class Stub:
    name = "stub"

    def visualization(self, case):
        return "stub"


def test_a_request_with_an_incomplete_context_is_not_put_to_the_model(monkeypatch):
    def chat(*args):
        raise AssertionError("the model was asked")

    monkeypatch.setattr(bench, "chat", chat)
    ref = bench.reference("full", "stub", "data", "stub")
    context = (Stub(), {"id": "model"}, None, None, {ref: "system"}, {ref: ["GET /api/jobs"]})
    record = bench.run_one((CASE, "full", 0), context)
    assert record["attempts"] == [] and record["environment"] == ["GET /api/jobs"]
    assert bench.outcome(record) == "environment"


def attempt(passed):
    return {
        "answer_kind": "config",
        "valid": True,
        "intent": passed,
        "passed": passed,
        "unrequested": [],
        "adjustment": None,
        "seconds": 1.0,
        "usage": {"total_tokens": 10},
    }


def test_environment_runs_are_counted_apart_from_the_scores():
    records = [
        {"case": "a", "variant": "full", "attempts": [attempt(True)], "environment": []},
        {"case": "b", "variant": "full", "attempts": [attempt(False)], "environment": []},
        {"case": "c", "variant": "full", "attempts": [], "environment": ["GET /api/jobs"]},
        {"case": "c", "variant": "none", "attempts": [], "environment": ["GET /api/jobs"]},
    ]
    rows = {row["variant"]: row for row in bench.summarize(records, 1)}
    full = rows["full"]
    assert (full["attempted"], full["environment"], full["runs"], full["pass"]) == (3, 1, 2, 0.5)
    assert rows["none"] == {"variant": "none", "attempted": 1, "environment": 1, "runs": 0}
