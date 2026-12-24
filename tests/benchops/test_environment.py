"""A run the bench's Galaxy could not fully serve is the environment's failure: never the model's, never scored."""

from benchops import model, stats
from benchops import run as bench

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
    corrections = bench.CORRECTION_ROUNDS

    def visualization(self, case):
        return "stub"

    def key(self, case, variant):
        return bench.reference(variant, "stub", case["dataset"], "stub")


def test_a_request_with_an_incomplete_context_is_not_put_to_the_model(monkeypatch):
    def chat(*args):
        raise AssertionError("the model was asked")

    monkeypatch.setattr(model, "chat", chat)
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
    rows = {row["variant"]: row for row in stats.summarize(records, bench.VARIANTS)}
    full = rows["full"]
    assert (full["attempted"], full["environment"], full["runs"], full["pass"]) == (3, 1, 2, 0.5)
    assert rows["none"] == {"variant": "none", "attempted": 1, "environment": 1, "errors": 0, "runs": 0}


def test_a_provider_that_does_not_answer_is_an_error_counted_apart_and_the_run_goes_on(monkeypatch):
    def chat(*args):
        raise TimeoutError("timed out")

    monkeypatch.setattr(model, "chat", chat)
    ref = bench.reference("full", "stub", "data", "stub")
    context = (Stub(), {"id": "model"}, None, None, {ref: "system"}, {ref: []})
    record = bench.run_one((CASE, "full", 0), context)
    assert record["error"] == "TimeoutError: timed out" and bench.outcome(record) == "error"
    rows = stats.summarize(
        [record, {"case": "a", "variant": "full", "attempts": [attempt(True)], "environment": []}], bench.VARIANTS
    )
    assert (rows[0]["attempted"], rows[0]["errors"], rows[0]["runs"], rows[0]["pass"]) == (2, 1, 1, 1.0)


def test_pass_at_one_is_the_first_answer_and_pass_the_corrected_one():
    corrected = {"case": "a", "variant": "full", "attempts": [attempt(False), attempt(True)], "environment": []}
    row = stats.summarize([corrected], bench.VARIANTS)[0]
    assert (row["pass@1"], row["pass"]) == (0.0, 1.0)


def test_the_interval_treats_a_cases_repeats_as_one_unit():
    steady = [[True] * 5 for _ in range(10)] + [[False] * 5 for _ in range(10)]
    low, high = stats.cluster_interval(steady)
    assert low < 0.35 and high > 0.65
    assert stats.cluster_interval(steady) == (low, high)
    assert stats.cluster_interval([[True, False]] * 20) == (0.5, 0.5)


def test_a_bench_with_help_runs_full_and_none_unless_asked():
    assert bench.MAIN_VARIANTS == ("full", "none") and set(bench.MAIN_VARIANTS) < set(bench.VARIANTS)


def test_each_phrasing_is_its_own_case_with_the_same_answers_and_a_register_tag():
    case = {**CASE, "tags": ["line"], "right": [SAVED], "phrasings": {"goal": "How did it change?"}}
    explicit, goal = bench.phrased([case])
    assert explicit["tags"] == ["line", "phrasing:explicit"] and "phrasings" not in explicit
    assert goal["id"] == "plain~goal" and goal["request"] == "How did it change?" and goal["phrasing_of"] == "plain"
    assert goal["tags"] == ["line", "phrasing:goal"] and goal["right"] == explicit["right"]


def test_the_bench_models_send_their_recommended_settings_with_a_source():
    import json

    models = {entry["id"]: entry for entry in json.loads(model.MODELS.read_text())["models"]}
    for name in ("js2-gpt-oss-120b", "js2-qwen-3.8-27b", "js2-gemma-4-31b-it"):
        assert models[name]["request"]["temperature"] == 1.0 and models[name]["request_source"].startswith("https://")


def test_the_phrasings_of_a_case_are_resampled_with_it():
    values = [(f"case{index}{suffix}", index < 10) for index in range(20) for suffix in ("", "~goal", "~domain")]
    clusters = stats.clustered(values)
    assert len(clusters) == 20 and all(len(cluster) == 3 for cluster in clusters)
    assert stats.cluster_interval(clusters) == stats.cluster_interval([[index < 10] for index in range(20)])
