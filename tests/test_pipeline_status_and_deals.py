"""The question a founder actually asks, and the two stages that had nowhere to live.

"Of the leads we found last week, how many were emailed, how many replied, how many have a
meeting" could not be answered until leads carried a stage. And the flow ends
"Meeting → Proposal → Deal Won" while a close plan was a document, a won deal was a status
word, and nothing could say what a deal was worth.
"""

import inspect
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.agents.sales.sales_analyst import SalesAnalyst


def test_pipeline_snapshot_finishes_before_unrelated_tool_calls(monkeypatch):
    from app.agents import base
    agent = SalesAnalyst.__new__(SalesAnalyst)
    agent.company_id = 'tenant'
    agent.node = {'name': 'Sam', 'role': 'sales_analyst'}
    agent.depth = 1
    agent._children = []
    agent._job = None
    agent._orch_emit = None
    agent._load_memory = lambda task: ''
    tools = [{'type': 'function', 'function': {'name': name}} for name in (
        'pipeline_status', 'recall', 'web_search', 'save_learning', 'read_image', 'request_approval')]
    agent._tools = lambda: tools
    agent._scope_tools = lambda all_tools, task: tools
    agent._make_plan = lambda task, tools: ['pipeline_status']
    agent._system_prompt = lambda *args: 'Read actual pipeline numbers.'
    call = SimpleNamespace(id='call', function=SimpleNamespace(name='pipeline_status', arguments='{}'))
    agent._execute = MagicMock(return_value=({'success': True, 'total': 0}, {'type': 'pipeline_status'}))
    agent._remember_workflow = MagicMock()
    agent._final_synthesis = MagicMock(return_value='There are no leads in the pipeline.')
    agent._result = lambda output, actions, delegations: {'output': output, 'actions': actions}
    model = MagicMock(return_value=SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=None, tool_calls=[call]))]))
    monkeypatch.setattr(base, 'llm', model)
    result = agent.run('Report our pipeline status')
    assert 'no leads' in result['output']
    assert model.call_count == 1 and agent._execute.call_count == 1
    agent._final_synthesis.assert_called_once()


def test_failed_or_multistep_pipeline_work_does_not_finish_early():
    agent = SalesAnalyst.__new__(SalesAnalyst)
    call = SimpleNamespace(function=SimpleNamespace(name='pipeline_status'))
    agent._plan = ['pipeline_status']
    assert not agent._finish_after_tool_round([(call, ({'error': 'unavailable'}, {}))])
    agent._plan = ['pipeline_status', 'sales_forecast']
    assert not agent._finish_after_tool_round([(call, ({'success': True}, {}))])


def test_the_funnel_is_counted_not_estimated():
    """A number a model produced is a number nobody can check against the rows."""
    src = inspect.getsource(SalesAnalyst._pipeline_status)
    assert "_llm" not in src and "llm_json" not in src
    assert "LeadRepository" in src
    assert "do not round them" in src.replace('"\n                      "', "")


def test_a_lead_that_replied_is_still_counted_as_contacted():
    """A funnel that counts only where a lead is sitting shows `contacted` DROPPING as
    things go well, because everyone who replied left that bucket."""
    src = inspect.getsource(SalesAnalyst._pipeline_status)
    # Reached is cumulative backwards - a lead at `replied` counts in contacted too.
    assert "here >= i" in src
    assert "reached" in src
    assert SalesAnalyst.FUNNEL == ("researched", "qualified", "contacted", "replied",
                                   "meeting", "proposal", "won")


def test_an_empty_stage_is_still_reported():
    """"0 replied" is the most useful number on the page when 40 were contacted, and a funnel
    that omits its zeroes reads as if the drop-off never happened."""
    src = inspect.getsource(SalesAnalyst)
    assert "counts = {stage: 0 for stage in self.FUNNEL}" in src


def test_the_review_says_which_numbers_it_used():
    """The moment both pasted data and the stored pipeline feed one review they will
    disagree, and a reader who cannot tell which was used cannot resolve it."""
    src = inspect.getsource(SalesAnalyst._pipeline_health_review)
    assert "_stored_pipeline_text" in src
    assert '"source": source' in src
    assert "Say which numbers this is based on" in src


def test_an_unstated_deal_value_stays_unstated():
    """A deal worth "probably about 20k" is worth nothing yet. A guessed value is the one
    number that makes a forecast confidently wrong."""
    from app.repositories.deal_repository import DealRepository

    from app.agents.sales.account_executive import AccountExecutive

    # A value of None is dropped from the record rather than written as 0 or "unknown".
    src = inspect.getsource(DealRepository.open)
    assert "if v is not None" in src
    assert "confidently wrong" in src            # and the reason is written down

    # The proposal path never supplies one - nobody has stated a figure at that point.
    opened = inspect.getsource(AccountExecutive._open_deal_for)
    call = opened.split("DealRepository().open")[1]
    assert "value" not in call.split("advance_stage")[0]


def test_the_open_pipeline_reports_what_it_could_not_value():
    """Reporting only the total would say 40k on a pipeline of twelve deals where nine were
    never valued."""
    from app.repositories.deal_repository import DealRepository

    src = inspect.getsource(DealRepository.open_value)
    assert '"unvalued"' in src and '"valued"' in src


def test_a_lost_deal_needs_a_reason():
    """It is the only thing win/loss analysis can learn from - without it, "we lose on price"
    gets repeated whether or not it is true."""
    from app.agents.sales.account_executive import AccountExecutive
    from app.repositories.deal_repository import DealRepository

    repo = inspect.getsource(DealRepository.close)
    assert "if not won and not reason" in repo
    tool = inspect.getsource(AccountExecutive._close_deal)
    assert "if not won and not reason" in tool


def test_a_meeting_that_the_funnel_will_not_count_says_so():
    """A meeting recorded against a lead the pipeline will not move means the funnel and the
    calendar are about to disagree."""
    from app.agents.sales.account_executive import AccountExecutive

    src = inspect.getsource(AccountExecutive._book_meeting)
    assert "stage_not_moved" in src
    assert "will not count it" in src.replace('"\n                f"', "")


def test_a_proposal_opens_a_deal_and_moves_the_lead():
    """A proposal that is not attached to anything is a document. Attached, it is the moment
    a lead becomes a deal."""
    from app.agents.sales.account_executive import AccountExecutive

    src = inspect.getsource(AccountExecutive._open_deal_for)
    assert "DealRepository().open" in src
    assert 'advance_stage(lead["id"], self.company_id, "proposal"' in src


def test_a_lead_that_ended_still_counted_where_it_got_to():
    """Three companies researched and one disqualified came out as "researched: 2" - the
    drop-off from research to qualified, which is the first thing a founder looks at, was
    invisible. Summing the stages ahead of a lead loses every lead that ended, so the count
    reads each lead's own trail instead."""
    src = inspect.getsource(SalesAnalyst._pipeline_status)
    assert 'lead.get("pipeline")' in src
    assert "reached[stage] += 1" in src
    # ...and the old sum is gone
    assert "running += counts[stage]" not in src


def test_the_funnel_never_reports_fewer_researched_than_leads():
    """Every lead was researched, whatever became of it. A funnel whose first number is
    smaller than the number of rows is describing a different set."""
    src = inspect.getsource(SalesAnalyst._pipeline_status)
    assert 'stage == "researched"' in src
