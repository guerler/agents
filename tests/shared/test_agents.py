import http.server
import json
import subprocess
import threading

import pytest

from shared import subject
from shared.entries import digest
from shared.scripted import scripted, tool_results


@pytest.fixture
def minimal(monkeypatch):
    monkeypatch.setenv(subject.AGENT_ENV, "minimal")
    subject.describe.cache_clear()
    yield
    subject.describe.cache_clear()


@pytest.fixture
def galaxy():
    class Galaxy(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = (
                {"id": "u1", "username": "tester", "email": "tester@example.org"}
                if self.path.startswith("/api/users/current")
                else {}
            )
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Galaxy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()


def test_an_agent_from_agents_publishes_what_the_grader_reads(minimal):
    described = subject.describe()
    assert described["agent"] == "minimal"
    assert described["record"] == {"starter": "", "resume_tool": None}
    assert described["policy"]["loop"]["max_steps"] > 0
    assert "jetstream2" in described["providers"]
    assert described["tools"]["run_tool"]["capability"] == "write"
    assert described["tools"]["show_visualization"]["capability"] == "read"


def test_an_agent_from_agents_answers_a_turn_with_entries_grading_reads(minimal, galaxy):
    with scripted([[("get_user", {})], "You are tester."]) as url:
        config = {"galaxy_root": galaxy, "galaxy_key": "k", "ai_base_url": url, "ai_model": "scripted"}
        requests = [{"op": "create", "config": config}, {"op": "turn", "text": "who am I?"}, {"op": "close"}]
        out = subprocess.run(
            subject.session(),
            input="".join(json.dumps(r) + "\n" for r in requests),
            capture_output=True,
            text=True,
            timeout=120,
        )
    replies = [json.loads(line) for line in out.stdout.splitlines() if line.strip()]
    result = replies[1]["result"]
    run = digest(result["entries"])
    assert result["status"] == "answered", out.stderr[-500:]
    assert run["tools"] == ["get_user"]
    assert json.loads(tool_results(result["entries"])[0]["content"])["data"]["username"] == "tester"
    assert run["chat"][-1] == {"role": "assistant", "content": "You are tester."}


def test_an_agent_named_in_agents_json_runs_its_session_with_its_design(monkeypatch):
    monkeypatch.setenv(subject.AGENT_ENV, "minimal+visualizations")
    subject.describe.cache_clear()
    try:
        described, plain = subject.describe(), None
        monkeypatch.setenv(subject.AGENT_ENV, "minimal")
        subject.describe.cache_clear()
        plain = subject.describe()
    finally:
        subject.describe.cache_clear()
    assert described["agent"] == "minimal+visualizations"
    assert "Visualizations are not tools" in described["prompt"]
    assert "Visualizations are not tools" not in plain["prompt"]
    assert described["tools"] == plain["tools"]


def test_an_agent_agents_json_lacks_is_refused(monkeypatch):
    with pytest.raises(SystemExit, match="tiny is not an agent"):
        subject.built("tiny")


def test_an_agent_with_an_overlay_builds_with_its_own_modules(monkeypatch):
    monkeypatch.setenv(subject.AGENT_ENV, "olit-0.0.20")
    subject.describe.cache_clear()
    try:
        described = subject.describe()
    finally:
        subject.describe.cache_clear()
    assert described["record"]["resume_tool"] == "notebook_resume"
    assert "notebook_resume" in described["tools"]
    assert "save_visualization" in described["tools"]


@pytest.mark.parametrize("agent", ["minimal+data", "smolagents+data"])
def test_a_design_adds_named_tools(monkeypatch, agent):
    monkeypatch.setenv(subject.AGENT_ENV, agent)
    subject.describe.cache_clear()
    try:
        tools = subject.describe()["tools"]
    finally:
        subject.describe.cache_clear()
    assert tools["run_python"]["capability"] == "local"
    assert tools["upload_file"]["capability"] == "write"
    assert "download_dataset" in tools


def test_a_withholding_design_leaves_tools_out_of_olit(monkeypatch):
    monkeypatch.setenv(subject.AGENT_ENV, "olit-subset")
    subject.describe.cache_clear()
    try:
        tools = subject.describe()["tools"]
    finally:
        subject.describe.cache_clear()
    assert "loom_propose" not in tools
    assert "run_tool" in tools
