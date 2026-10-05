"""A step of a plan never writes to a lead directly; its emails wait for the founder.

Sales direct delivery sends without an approval. The standing work uses it on its own
cadence. A plan step - now every week's mission - runs with nobody watching, and the
outreach writer's send tool was cleared for unattended runs back when it always raised an
approval. Without a hold, "draft a follow-up for Surfe" as part of the week would have
mailed Surfe a day after the first email.
"""
import re
from pathlib import Path

from app.agents.sales.outreach_specialist import OutreachSpecialist

ROOT = Path(__file__).resolve().parents[1]


class Delivery:
    def __init__(self, on):
        self.enabled = on


def writer(**flags):
    w = OutreachSpecialist.__new__(OutreachSpecialist)
    w.company_id = "co"
    for k, v in flags.items():
        setattr(w, k, v)
    return w


def test_a_run_that_holds_sends_never_sends_directly():
    assert writer()._sends_directly(Delivery(True)) is True        # the standing work's case
    assert writer()._sends_directly(Delivery(False)) is False
    assert writer(_hold_sends=True)._sends_directly(Delivery(True)) is False
    # an unattended run is not, by itself, a held one: the department loop's own first
    # emails go out under the workspace's delivery policy
    assert writer(_restricted=True, _drafts_allowed=True)._sends_directly(Delivery(True)) is True


def test_both_ways_out_of_the_writer_ask_the_same_question():
    src = (ROOT / "app/agents/sales/outreach_specialist.py").read_text(encoding="utf-8")
    assert "if self._sends_directly():" in src                         # a reply to a lead
    assert "if self._sends_directly(delivery):" in src                 # a first email
    assert "if delivery.enabled:" not in src
    assert "if SalesDeliveryService(self.company_id).enabled:" not in src


def test_the_hold_is_carried_wherever_the_drafts_flag_is():
    """A boundary that stops at the first hop is not a boundary: the step would hand the
    email to a director, who hands it to the writer."""
    for rel in ("app/agents/base.py", "app/agents/ceo/delegation.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        carried = re.findall(r"(\w+)\._drafts_allowed = getattr\(self, \"_drafts_allowed\"", src)
        held = re.findall(r"(\w+)\._hold_sends = getattr\(self, \"_hold_sends\"", src)
        assert carried and sorted(carried) == sorted(held), rel


def test_the_plan_runner_holds_sends_for_every_step(monkeypatch):
    from app.agents.ceo import agent as ceo
    from app.services.company.initiative_runner import InitiativeRunner

    seen = {}

    class Alex:
        def __init__(self, company_id):
            pass

        def run(self, company, history, user_message):
            seen.update(hold=getattr(self, "_hold_sends", None),
                        drafts=getattr(self, "_drafts_allowed", None))
            return '{"status": "done", "summary": "ok"}', []

    monkeypatch.setattr(ceo, "CeoAgent", Alex)
    step = {"id": "s", "title": "Find out why the lookups failed", "team": "Sales",
            "initiative_id": "p", "due_date": "2026-10-06"}
    InitiativeRunner()._run_team({"id": "co"}, step, [step])
    assert seen == {"hold": True, "drafts": True}
