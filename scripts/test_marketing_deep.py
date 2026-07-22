#!/usr/bin/env python3
"""
Deep integration test for the Marketing department agent chain.

Tests the FULL delegation flow: CeoAgent → Director (Taylor) → Specialists
with real LLM calls, web search, memory, and delegation.

Usage:
    cd OrgOsBackend
    $env:PYTHONPATH = "."
    py scripts/test_marketing_deep.py
"""

import json
import os
import sys
import time
import textwrap
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger("test_marketing")

# ── Colours for terminal output ──────────────────────────────────────────────
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"


def header(text: str):
    print(f"\n{'='*70}")
    print(f"{BOLD}{CYAN}  {text}{RESET}")
    print(f"{'='*70}\n")


def subheader(text: str):
    print(f"\n{BOLD}{YELLOW}▸ {text}{RESET}")


def ok(msg: str):
    print(f"  {GREEN}✓{RESET} {msg}")


def fail(msg: str):
    print(f"  {RED}✗{RESET} {msg}")


def info(msg: str):
    print(f"  {DIM}{msg}{RESET}")


def truncate(text: str, n: int = 200) -> str:
    text = text.replace("\n", " ").strip()
    return text[:n] + "…" if len(text) > n else text


# ── Find a real company + marketing department ──────────────────────────────

def find_company_and_dept():
    """Find a company with an active Marketing department."""
    depts = supabase.table("departments").select("id, name, company_id").eq("name", "Marketing").limit(1).execute()
    if not depts.data:
        print(f"{RED}No Marketing department found in DB. Run onboarding first.{RESET}")
        sys.exit(1)
    dept = depts.data[0]
    company_id = dept["company_id"]
    company = supabase.table("companies").select("*").eq("id", company_id).limit(1).execute()
    company_data = company.data[0] if company.data else {"id": company_id, "name": "Test Company"}
    print(f"Company:    {BOLD}{company_data.get('name', company_id)}{RESET}")
    print(f"Dept:       Marketing ({dept['id'][:8]}…)")
    return company_id, dept["id"], company_data


def check_agents(dept_id: str):
    """List all agents in marketing and verify the hierarchy."""
    from app.repositories.agent_repository import AgentRepository
    repo = AgentRepository()
    agents = repo.get_by_department(dept_id)
    print(f"\nAgents in Marketing: {len(agents)}")
    
    expected_roles = {
        "marketing_director", "research_analyst", "seo_specialist",
        "content_writer", "brand_voice_specialist", "campaign_manager",
        "meta_ads_manager", "google_ads_manager",
        "email_marketing_manager", "account_manager", "social_media_manager",
    }
    found_roles = {a.get("role") for a in agents}
    
    director = None
    for a in agents:
        role = a.get("role", "")
        name = a.get("name", "?")
        node_type = a.get("node_type", "?")
        parent = a.get("parent_id")
        field = a.get("field", "")
        marker = "**" if node_type == "director" else "  "
        print(f"  {marker} {name:20s} {role:30s} {node_type:12s} {field}")
        if node_type == "director":
            director = a

    missing = expected_roles - found_roles
    if missing:
        fail(f"Missing roles: {missing}")
    else:
        ok(f"All {len(expected_roles)} expected roles present")

    if director:
        children = repo.get_children(director["id"])
        ok(f"Director '{director.get('name')}' has {len(children)} direct reports")
        if len(children) < 5:
            fail(f"Expected at least 5 direct reports, got {len(children)}")
    else:
        fail("No director found!")

    return agents, director


# ── Test: Direct agent execution (no CEO) ────────────────────────────────────

def test_director_direct(company_id: str, director: dict):
    """Test Taylor (director) directly with a marketing task."""
    header("TEST 1: Director Direct - Taylor runs a marketing plan")
    from app.agents.registry import agent_for

    task = (
        "Create a marketing strategy for a B2B SaaS product that helps small businesses "
        "manage invoices. Target audience is Indian SMB founders aged 25-45. Budget is "
        "₹2 lakh per month. We want to focus on Meta ads, SEO content, and email nurture. "
        "Delegate to your team."
    )
    info(f"Task: {truncate(task, 150)}")
    
    start = time.time()
    agent = agent_for(company_id, director)
    result = agent.run(task)
    elapsed = time.time() - start

    output = result.get("output", "")
    actions = result.get("actions", [])
    delegations = result.get("delegations", [])

    subheader(f"Result ({elapsed:.1f}s)")
    print(f"  Output length: {len(output)} chars")
    print(f"  Actions: {len(actions)}")
    print(f"  Delegations: {len(delegations)}")

    if delegations:
        ok(f"Taylor delegated to {len(delegations)} specialists:")
        for d in delegations:
            to = d.get("to", "?")
            name = d.get("name", "?")
            out_len = len(d.get("output", ""))
            print(f"    → {name} ({to}): {out_len} chars output")
    else:
        fail("No delegations - Taylor did everything alone (should delegate)")

    checks = {
        "Output not empty": len(output) > 100,
        "No 'I am an AI'": "i am an ai" not in output.lower(),
        "Has concrete content": any(w in output.lower() for w in ["audience", "channel", "budget", "campaign", "seo", "content"]),
        "Mentions team/specialists": any(w in output.lower() for w in ["morgan", "reese", "blake", "elliot", "quinn", "parker", "skylar"]) or len(delegations) > 0,
    }
    for label, passed in checks.items():
        (ok if passed else fail)(label)

    subheader("Output preview")
    for line in output.split("\n")[:15]:
        print(f"  {DIM}{line}{RESET}")

    return result


# ── Test: CEO delegates to Marketing ─────────────────────────────────────────

def test_ceo_delegation(company_id: str, company_data: dict):
    """Test CeoAgent → Marketing Director → Specialists chain."""
    header("TEST 2: CEO → Marketing (full chain)")
    from app.agents.ceo_agent import CeoAgent

    user_msg = "I want to launch a lead generation campaign for our invoice SaaS targeting Indian SMB founders. Budget 2 lakhs. Plan everything."

    info(f"User: {truncate(user_msg, 120)}")

    start = time.time()
    agent = CeoAgent(company_id)
    reply, actions = agent.run(company_data, [], user_msg)
    elapsed = time.time() - start

    subheader(f"Result ({elapsed:.1f}s)")
    print(f"  Reply length: {len(reply)} chars")
    print(f"  Actions: {len(actions)}")

    action_types = [a.get("type") for a in actions]
    delegated = "department_delegated" in action_types

    checks = {
        "Reply not empty": len(reply) > 50,
        "Delegated to Marketing": delegated,
        "No 'I am an AI'": "i am an ai" not in reply.lower(),
        "Not a refusal": not any(w in reply.lower() for w in ["i can't", "i cannot", "i'm unable"]),
        "Has substance": len(reply) > 200,
    }
    for label, passed in checks.items():
        (ok if passed else fail)(label)

    if delegated:
        ok("CEO properly routed to Marketing department")
    else:
        fail("CEO did NOT delegate - answered itself (should use Marketing team)")
        info(f"Action types seen: {action_types}")

    subheader("Reply preview")
    for line in reply.split("\n")[:12]:
        print(f"  {DIM}{line}{RESET}")

    return reply, actions


# ── Test: Specialist quality (individual agents) ─────────────────────────────

def test_specialist(company_id: str, dept_id: str, role: str, task: str, expected_words: list[str]):
    """Test a single specialist agent directly."""
    from app.repositories.agent_repository import AgentRepository
    from app.agents.registry import agent_for

    repo = AgentRepository()
    node = repo.find_in_department(dept_id, role)
    if not node:
        fail(f"Agent '{role}' not found in department")
        return None

    name = node.get("name", "?")
    subheader(f"{name} ({role})")
    info(f"Task: {truncate(task, 120)}")

    start = time.time()
    agent = agent_for(company_id, node)
    result = agent.run(task)
    elapsed = time.time() - start

    output = result.get("output", "")
    actions = result.get("actions", [])

    print(f"  ⏱ {elapsed:.1f}s  |  {len(output)} chars  |  {len(actions)} actions")

    checks = {
        "Output produced": len(output) > 50,
        "No AI disclosure": "i am an ai" not in output.lower(),
    }
    for word in expected_words:
        checks[f"Contains '{word}'"] = word.lower() in output.lower()

    for label, passed in checks.items():
        (ok if passed else fail)(label)

    print(f"  {DIM}{truncate(output, 180)}{RESET}")
    return result


def test_all_specialists(company_id: str, dept_id: str):
    """Test each specialist agent with a realistic task."""
    header("TEST 3: Individual Specialist Quality")

    tests = [
        ("research_analyst", 
         "Research the Indian B2B SaaS market for invoice/billing software. Who are the top 5 competitors? What's the market size?",
         ["competitor", "market"]),
        
        ("seo_specialist",
         "Do keyword research for an invoice management SaaS targeting Indian small businesses. Find 10 high-intent keywords.",
         ["keyword", "search"]),
        
        ("content_writer",
         "Write a blog post outline about '5 Invoice Mistakes Indian Freelancers Make' - include hook, sections, CTA.",
         ["invoice", "freelancer"]),
        
        ("brand_voice_specialist",
         "Create brand voice guidelines for an invoice SaaS called 'BillEasy' - tone, dos, don'ts, sample lines.",
         ["tone", "voice"]),
        
        ("campaign_manager",
         "Plan a 30-day Meta+Google campaign for BillEasy invoice SaaS. Budget ₹2L. Goal: 500 signups.",
         ["campaign", "budget"]),
        
        ("email_marketing_manager",
         "Design a 5-email welcome sequence for new BillEasy signups. Include subject lines, send timing, and goal for each email.",
         ["email", "subject"]),
        
        ("social_media_manager",
         "Create a 1-week social media calendar for BillEasy - LinkedIn + Instagram. 2 posts per day per platform.",
         ["linkedin", "instagram"]),
        
        ("account_manager",
         "Prepare a quarterly business review deck outline for our biggest client 'TechCorp' who pays ₹5L/month.",
         ["review", "client"]),
    ]

    results = {}
    for role, task, expected in tests:
        r = test_specialist(company_id, dept_id, role, task, expected)
        results[role] = r
        print()  # spacing

    return results


# ── Test: Memory persistence ─────────────────────────────────────────────────

def test_memory(company_id: str, dept_id: str):
    """Test that agents save and recall memory."""
    header("TEST 4: Memory - Save & Recall")
    from app.repositories.agent_repository import AgentRepository
    from app.agents.registry import agent_for

    repo = AgentRepository()
    director = repo.find_in_department(dept_id, "marketing_director")
    if not director:
        fail("Director not found")
        return

    subheader("Phase 1: First task (should save to memory)")
    task1 = "Our brand positioning is 'Simple invoicing for busy Indian founders'. Remember this."
    agent1 = agent_for(company_id, director)
    r1 = agent1.run(task1)
    ok(f"Task 1 done: {len(r1.get('output', ''))} chars")
    info(f"Preview: {truncate(r1.get('output', ''), 150)}")

    subheader("Phase 2: Second task (should recall from memory)")
    task2 = "What's our brand positioning? Write 3 ad headlines that match it."
    agent2 = agent_for(company_id, director)
    r2 = agent2.run(task2)
    output2 = r2.get("output", "").lower()

    recall_used = any(a.get("type") == "memory_recalled" for a in r2.get("actions", []))
    has_positioning = "simple" in output2 or "invoic" in output2 or "founder" in output2

    ok(f"Task 2 done: {len(r2.get('output', ''))} chars")
    (ok if recall_used else fail)("Used recall tool")
    (ok if has_positioning else fail)("Referenced the saved positioning")
    info(f"Preview: {truncate(r2.get('output', ''), 150)}")


# ── Test: Follow-up conversation ─────────────────────────────────────────────

def test_followup(company_id: str, company_data: dict):
    """Test multi-turn conversation through CEO - does context carry?"""
    header("TEST 5: Multi-turn Follow-up")
    from app.agents.ceo_agent import CeoAgent

    turns = [
        "I want to run a marketing campaign for our invoice SaaS product BillEasy.",
        "Focus on SEO content and email nurture. No paid ads for now.",
        "What keywords should we target first?",
    ]

    session_history = []
    
    for i, user_msg in enumerate(turns, 1):
        subheader(f"Turn {i}")
        info(f"User: {user_msg}")

        agent = CeoAgent(company_id)
        reply, actions = agent.run(company_data, session_history, user_msg)

        session_history.append({"role": "user", "content": user_msg})
        session_history.append({"role": "assistant", "content": reply})

        action_types = [a.get("type") for a in actions]
        print(f"  Reply: {len(reply)} chars | Actions: {action_types}")
        print(f"  {DIM}{truncate(reply, 150)}{RESET}")

        if i == 1:
            (ok if len(reply) > 50 else fail)("First reply not empty")
        if i == 3:
            has_keywords = any(w in reply.lower() for w in ["keyword", "search", "seo", "term", "query"])
            (ok if has_keywords else fail)("Turn 3 talks about keywords (contextual)")
            delegated = "department_delegated" in action_types
            if delegated:
                ok("Delegated SEO work to Marketing team")


# ── Test: Delegation depth ───────────────────────────────────────────────────

def test_delegation_depth(company_id: str, dept_id: str):
    """Test that director delegates AND specialists sub-delegate if they have children."""
    header("TEST 6: Delegation Depth - Director → Campaign Manager → Ads Specialists")
    from app.repositories.agent_repository import AgentRepository
    from app.agents.registry import agent_for

    repo = AgentRepository()
    
    campaign_mgr = repo.find_in_department(dept_id, "campaign_manager")
    if not campaign_mgr:
        fail("Campaign manager not found")
        return

    children = repo.get_children(campaign_mgr["id"])
    info(f"Parker's direct reports: {[c.get('role') for c in children]}")

    if not children:
        info("Parker has no children - delegation depth test N/A")
        return

    task = "Plan a Meta + Google ads campaign for BillEasy. Budget ₹1.5L. Target: Indian SMB founders 25-45. Delegate to your ads specialists."
    
    agent = agent_for(company_id, campaign_mgr)
    result = agent.run(task)
    delegations = result.get("delegations", [])

    if delegations:
        ok(f"Parker delegated to {len(delegations)} sub-agents:")
        for d in delegations:
            print(f"    → {d.get('name', '?')} ({d.get('to', '?')})")
    else:
        info("Parker handled it himself (may be correct depending on depth limit)")

    ok(f"Output: {len(result.get('output', ''))} chars")


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    header("DEEP MARKETING DEPARTMENT TEST")
    print(f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"LLM Provider: {os.getenv('LLM_PROVIDER', 'gemini')}")
    print()

    company_id, dept_id, company_data = find_company_and_dept()
    agents, director = check_agents(dept_id)

    if not director:
        print(f"\n{RED}Cannot continue without a director. Aborting.{RESET}")
        sys.exit(1)

    total_start = time.time()

    # Run tests sequentially - each takes real LLM time
    test_director_direct(company_id, director)
    test_ceo_delegation(company_id, company_data)
    test_all_specialists(company_id, dept_id)
    test_memory(company_id, dept_id)
    test_followup(company_id, company_data)
    test_delegation_depth(company_id, dept_id)

    total_elapsed = time.time() - total_start

    header("TEST COMPLETE")
    print(f"Total time: {total_elapsed:.0f}s ({total_elapsed/60:.1f} min)")
    print(f"Done at: {time.strftime('%H:%M:%S')}")


if __name__ == "__main__":
    main()
