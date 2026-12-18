import asyncio
import sys
import time

from shared import session

AGENT = """
import json, sys, time
sys.stdin.readline()
print(json.dumps({"result": {}}), flush=True)
time.sleep(60)
"""

LAUNCHER = f"""
import subprocess, sys
subprocess.run([sys.executable, "-c", {AGENT!r}])
"""


def test_close_ends_an_agent_a_launcher_started(monkeypatch):
    monkeypatch.setattr(session.subject, "session", lambda: [sys.executable, "-c", LAUNCHER])
    monkeypatch.setattr(session, "CLOSE_SECONDS", 0.5)

    async def run():
        opened = await session.Session({}).init()
        started = time.monotonic()
        await asyncio.wait_for(opened.close(), timeout=5)
        return time.monotonic() - started

    assert asyncio.run(run()) < 5
