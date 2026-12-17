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
        "exchanges": 3,
        "prompt_tokens": 100,
        "completion_tokens": 20,
    }
