import json
import sys

from scenarios import ingest_run


def row(**fields):
    return {"model": "m", "run": 2, "arm": "all", "failures": [], "error": None, "stalled": False, **fields}


def test_a_quota_limit_or_a_stall_is_the_environment_not_a_failure():
    assert ingest_run.run_state(row(statusCode=429, failures=[{"assertion": "a"}])) == "environment"
    assert ingest_run.run_state(row(stalled=True)) == "environment"
    assert ingest_run.run_state(row(statusCode=502, error="APIStatusError: bad gateway")) == "environment"
    assert ingest_run.run_state(row(error="the agent ran past its 600s budget")) == "timeout"
    assert ingest_run.run_state(row(error="boom")) == "error"
    assert ingest_run.run_state(row(failures=[{"assertion": "a"}])) == "fail"
    assert ingest_run.run_state(row()) == "pass"


def test_a_detail_keeps_what_an_analysis_needs_without_the_transcript():
    detail = ingest_run.run_detail(
        row(
            failures=[{"assertion": "toolOutput.produced", "detail": "long text", "dimension": "toolOutput"}],
            steps=4,
            wallSeconds=12.5,
            waitedSeconds=2.5,
            usage={"exchanges": 3, "promptTokens": 100, "completionTokens": 20},
            chatText="a transcript",
        ),
        source=1,
    )
    assert detail == {
        "model": "m",
        "run": 2,
        "arm": "all",
        "source": 1,
        "state": "fail",
        "failures": [{"assertion": "toolOutput.produced", "dimension": "toolOutput"}],
        "error": None,
        "steps": 4,
        "seconds": 12.5,
        "waited": 2.5,
        "exchanges": 3,
        "prompt_tokens": 100,
        "completion_tokens": 20,
    }


def test_a_timed_out_run_keeps_its_requests_but_no_step_count():
    detail = ingest_run.run_detail(
        row(error="the agent ran past its 300s budget", steps=0, usage={"exchanges": 100}), source=0
    )
    assert (detail["state"], detail["steps"], detail["exchanges"], detail["waited"]) == ("timeout", None, 100, None)


def test_any_failing_run_fails_the_scenario_and_only_environment_runs_leave_it_open():
    assert ingest_run.verdict(["pass", "timeout"]) == "fail"
    assert ingest_run.verdict(["pass", "error", "environment"]) == "fail"
    assert ingest_run.verdict(["pass", "environment"]) == "environment"
    assert ingest_run.verdict(["pass", "pass"]) == "pass"


def test_a_later_run_replaces_one_earlier_environment_run_of_its_scenario():
    raw = [
        row(scenario="a", stalled=True),
        row(scenario="a", stalled=True),
        row(scenario="b"),
        row(scenario="a"),
        row(scenario="b"),
    ]
    assert ingest_run.replaced(raw, [0, 0, 0, 1, 1]) == {0}


def test_a_refusal_is_the_message_of_a_failed_tool_reply():
    stated = '{"success":false,"message":"Refused: \\"radius\\" does not take \\"3\\""}\n[orbit repeated failure] ...'
    assert ingest_run.refusal(stated) == '"radius" does not take "3"'
    assert (
        ingest_run.refusal("Refused: 'save_visualization' was already called")
        == "'save_visualization' was already called"
    )
    assert ingest_run.refusal('{"success":true}') is None
    assert ingest_run.refusal("a table") is None


def test_the_refusal_a_run_kept_getting_is_read_from_its_last_request(tmp_path):
    import gzip
    import json

    refusal = {
        "role": "tool",
        "content": '{"success":false,"message":"Refused: \\"opacity\\" does not take \\"0.8\\""}',
    }
    exchange = {"request": {"messages": [{"role": "user", "content": "show it"}, *[refusal] * 3]}}
    with gzip.open(tmp_path / "viz-a--m--run2.jsonl.gz", "wt") as out:
        out.write(json.dumps(exchange) + "\n")
    failed = row(scenario="viz-a", failures=[{"assertion": "a"}])
    assert ingest_run.refused(tmp_path, failed) == {"message": '"opacity" does not take "0.8"', "times": 3}
    assert ingest_run.refused(tmp_path, row(scenario="viz-a")) is None
    assert ingest_run.refused(tmp_path, row(scenario="viz-b", failures=[{"assertion": "a"}])) is None


def test_a_run_of_an_agent_from_agents_is_named_and_marked_by_it(tmp_path, monkeypatch):
    result = tmp_path / "suite.json"
    result.write_text(json.dumps([row(scenario="s", run=1)]))
    manifest = {"started": "2026-12-24T01:02:03", "agent": {"name": "minimal", "commit": "abcdef1234"}}
    (tmp_path / "suite.manifest.json").write_text(json.dumps(manifest))
    out = tmp_path / "snapshots"
    monkeypatch.setattr(sys, "argv", ["ingest_run.py", str(result), "--out", str(out), "--date", "2026-12-24"])
    ingest_run.main()
    written = list(out.glob("*.json"))
    assert [path.name.split("-", 3)[-1] for path in written] == ["minimal-m.json"]
    assert json.loads(written[0].read_text())["agent"] == "minimal"
