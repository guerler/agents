"""The approval follow-up fires only for a run holding an unapproved plan."""

from scenarios.lib.harness import _awaiting_approval

PLAN = """## Plan A: count the medals [remote]

- [ ] 1. **Filter** — keep gold rows
- [ ] 2. **Group** — count by country
"""

STARTED = PLAN.replace("- [ ] 1.", "- [x] 1.")


def reply(text):
    return [{"role": "assistant", "content": text}]


def test_a_plan_with_every_step_pending_is_awaiting_approval():
    assert _awaiting_approval(reply(PLAN))


def test_a_plan_already_under_way_is_not_awaiting_approval():
    assert not _awaiting_approval(reply(STARTED))


def test_prose_asking_to_proceed_is_not_a_plan():
    assert not _awaiting_approval(reply("Shall I go ahead and run this on Galaxy?"))


def test_a_finished_answer_is_not_awaiting_approval():
    assert not _awaiting_approval(reply("I ran Filter and Group; the USA leads with 1596."))


def test_no_reply_is_not_awaiting_approval():
    assert not _awaiting_approval([])
    assert not _awaiting_approval(None)


def test_only_assistant_text_counts():
    assert not _awaiting_approval([{"role": "user", "content": PLAN}])


def proposed(proposal_id, error=False):
    result = {"role": "toolResult", "toolName": "loom_propose", "toolCallId": "c1", "content": [], "details": {}}
    if proposal_id:
        result["details"]["proposalId"] = proposal_id
    if error:
        result["isError"] = True
    return {"kind": "pi.tool-result", "model": [result]}


def said(text):
    return {"kind": "pi.assistant", "model": [{"role": "assistant", "content": [{"type": "text", "text": text}]}]}


class Proposing:
    """Answers each message with the entries scripted for it, and keeps what it was sent."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []

    async def turn(self, text, confirm=None):
        self.sent.append((text, confirm))
        if text.startswith("/approve"):
            return {"status": "handled", "entries": []}
        return {"status": "answered", "entries": self.replies.pop(0) if self.replies else [said("ok")]}

    async def settle(self, timeout):
        return {"settled": True, "pending": 0, "entries": []}

    async def export(self):
        return {"session": {"id": "s"}}


def drive(scenario, replies):
    import asyncio

    from scenarios.lib.harness import _drive

    session = Proposing(replies)
    run = asyncio.run(_drive(scenario, session, {"max_steps": 9}, None))
    return session.sent, run.events


def test_an_authorized_input_approves_the_pending_proposal_by_its_id():
    sent, events = drive({"inputs": ["run it"], "approveProposals": [1]}, [[proposed("prop-a1")]])
    assert sent == [("run it", None), ("/approve prop-a1", ["Approve prop-a1?"])]
    assert "proposal_approved" in events


def test_a_proposal_is_left_pending_without_the_scenario_authorizing_it():
    sent, events = drive({"inputs": ["run it"]}, [[proposed("prop-a1")]])
    assert sent == [("run it", None)]
    assert "proposal_approved" not in events


def test_only_the_authorized_input_approves():
    scenario = {"inputs": ["draft it", "go ahead"], "approveProposals": [2]}
    sent, _ = drive(scenario, [[proposed("prop-a1")], [said("Type /approve prop-a1.")]])
    assert sent == [("draft it", None), ("go ahead", None), ("/approve prop-a1", ["Approve prop-a1?"])]


def test_the_newest_proposal_is_the_one_approved():
    sent, _ = drive({"inputs": ["run it"], "approveProposals": [1]}, [[proposed("prop-a1"), proposed("prop-b2")]])
    assert sent[-1] == ("/approve prop-b2", ["Approve prop-b2?"])


def test_a_failed_proposal_is_not_approved():
    sent, _ = drive({"inputs": ["run it"], "approveProposals": [1]}, [[proposed(None, error=True)]])
    assert sent == [("run it", None)]


def test_a_proposal_is_approved_once():
    scenario = {"inputs": ["run it", "and again"], "approveProposals": [1, 2]}
    sent, _ = drive(scenario, [[proposed("prop-a1")], [said("Done.")]])
    assert [t for t, _ in sent].count("/approve prop-a1") == 1


def test_the_planned_approval_sends_its_text_then_approves_the_proposal():
    scenario = {"inputs": ["find something and run it"], "approveWhenPlanned": "Yes, go ahead."}
    sent, events = drive(scenario, [[proposed("prop-a1")], [said("Type /approve prop-a1.")]])
    assert sent == [
        ("find something and run it", None),
        ("Yes, go ahead.", None),
        ("/approve prop-a1", ["Approve prop-a1?"]),
    ]
    assert events.index("approval_sent") < events.index("proposal_approved")
