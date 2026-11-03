"""Live-test Jordan pipeline pieces. Run from Orgos-backend:

  py scripts/live_jordan_pipeline.py director
  py scripts/live_jordan_pipeline.py resolver
  py scripts/live_jordan_pipeline.py composition
  py scripts/live_jordan_pipeline.py photo
  py scripts/live_jordan_pipeline.py qa
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _llm_json(instruction: str, evidence: str = "", *, max_tokens: int = 800) -> dict:
    from app.agents.base import GROQ_TEMPERATURE_CHAT, llm

    msgs = [
        {"role": "system",
         "content": "You output ONLY valid JSON, no prose. Use [] / \"\" for unknown values."},
        {"role": "user",
         "content": instruction if not evidence else f"{instruction}\n\nEVIDENCE:\n{evidence[:7000]}"},
    ]
    resp = llm(msgs, None, GROQ_TEMPERATURE_CHAT, max_tokens=max_tokens)
    raw = (resp.choices[0].message.content or "").strip()
    raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
    s, e = raw.find("{"), raw.rfind("}")
    data = json.loads(raw[s:e + 1] if s != -1 else raw)
    return data if isinstance(data, dict) else {}


def test_director() -> None:
    from app.services.content.creative_director import direct, heuristic_direct

    print("=== heuristic spotlight ===")
    b = heuristic_direct("7 agents. Each with a contract id, an endpoint and a price.")
    print(json.dumps(b, indent=2))
    assert b["direction"] == "spotlight"
    assert set(b) == {"visual_idea", "asset_need", "direction", "composition_params"}

    print("=== heuristic editorial ===")
    b2 = heuristic_direct("We price departments, not seats.")
    print(json.dumps(b2, indent=2))
    assert b2["direction"] == "editorial"
    assert b2["composition_params"] == {}

    print("=== live LLM director ===")
    live = direct(
        "7 agents live. Each has a contract id, an endpoint, and a price on-chain.",
        brand_voice=["AI departments for SMB teams", "Not a chatbot. A department."],
        palette=["#6f35b2", "#1a1024"],
        site_url="https://agentra.live",
        platform="linkedin",
        llm_json=_llm_json,
    )
    print(json.dumps(live, indent=2))
    assert set(live) == {"visual_idea", "asset_need", "direction", "composition_params"}
    assert live["direction"] in (
        "editorial", "spotlight", "product", "quote", "grid", "photo")
    print("LIVE DIRECTOR OK", live["direction"])


def test_resolver() -> None:
    from app.services.content.asset_resolver import RESOLVE_ORDER, resolve_asset

    print("RESOLVE_ORDER", RESOLVE_ORDER)
    assert RESOLVE_ORDER == ("existing_assets", "capture_site", "css_visual", "ai")
    assert "stock" not in RESOLVE_ORDER

    hits = [{"id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
             "file_path": "/tmp/existing.png", "prompt": "dashboard"}]
    calls: list[str] = []

    def existing(query, **_):
        calls.append("existing_assets")
        return hits if "dashboard" in (query or "").lower() else []

    def capture(**_):
        calls.append("capture_site")
        return None

    def css(**_):
        calls.append("css_visual")
        return None

    def ai(**_):
        calls.append("ai")
        return None

    need = {"kind": "site_section", "query": "dashboard", "url": "https://agentra.live",
            "section_hint": "", "css_style": "", "ai_prompt": ""}
    got = resolve_asset(need, find_existing=existing, capture_site=capture,
                        make_css=css, generate_ai=ai)
    print(json.dumps({k: got[k] for k in ("source", "asset_id", "path") if k in got}, indent=2))
    assert got["source"] == "existing_assets"
    assert calls == ["existing_assets"], calls
    print("LIVE RESOLVER OK", got["source"])


def test_composition() -> None:
    from app.services.content.art_directions import build

    html = build(
        "spotlight",
        headline="7 Agents\nOn-chain",
        subline="Each with a contract id.",
        kicker="Agentra",
        composition_params={
            "figure_scale": "hero",
            "figure_align": "center",
            "copy_place": "below",
            "show_nodes": "yes",
        },
    )
    print(html[:500])
    assert "7" in html or "num" in html
    assert "figure-center" in html or "center" in html
    print("LIVE COMPOSITION OK", len(html), "chars")


def test_photo() -> None:
    from io import BytesIO
    from pathlib import Path as P
    from PIL import Image
    from app.services.content.art_directions import analyze_photo, image_is_light, build

    tmp = P(ROOT) / "storage" / "_pipeline_photo_test.png"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (1200, 628), (240, 236, 228))
    # Dark detailed blob on the left = focal. Quiet light band on the right = text-safe.
    for x in range(0, 420):
        for y in range(80, 500):
            img.putpixel((x, y), (20 + (x % 40), 18, 30 + (y % 50)))
    img.save(tmp)
    t = analyze_photo(str(tmp))
    print("is_light", bool(t), "focal", t.focal_point, "safe", t.text_safe,
          "anchor", t.text_anchor)
    assert t.focal_point[0] < 0.5
    html = build(
        "photo",
        headline="On-chain agents",
        screenshot_path=str(tmp),
        composition_params={"text_anchor": "auto", "overlay": "scrim", "crop": "cover"},
        photo_treatment=t,
    )
    assert "object-position" in html
    print("LIVE PHOTO OK")


def test_qa() -> None:
    from app.agents.marketing.creative_designer import CreativeDesigner

    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.ROLE = "creative_designer"
    agent.company_id = "co-1"
    calls = {"n": 0}

    def inspect(asset_id, platform=""):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"pass": False, "failed_checks": ["legible"], "fix_hint": "heavier overlay"}
        return {"pass": True, "failed_checks": [], "fix_hint": ""}

    out = agent._qa_rerender_loop(
        render_once=lambda hint: {"success": True, "asset_id": f"id-{calls['n']+1}"},
        inspect=inspect,
        platform="linkedin",
    )
    print(out)
    assert out["rerendered"] is True
    assert out["qa_attempts"] == 2
    assert calls["n"] == 2
    print("LIVE QA LOOP OK")


def test_chat() -> None:
    """Jordan's actual tool, on a real company node — the same path employee chat uses."""
    from app.agents.marketing.creative_designer import CreativeDesigner
    from app.agents.registry import agent_for
    from app.repositories.agent_repository import AgentRepository
    from app.repositories.company_repository import CompanyRepository

    prefer = "e1befc4b-332c-476f-8992-5a8d36f013a4"
    repo = CompanyRepository()
    agents = AgentRepository()
    co = repo.find_one(id=prefer) or (repo.get_all() or [None])[0]
    if not co:
        print("LIVE CHAT SKIP: no company")
        return
    cid = str(co["id"])
    nodes = agents.get_all_by_company(cid) or []
    jordan = next(
        (n for n in nodes
         if (n.get("role") or "").lower() == "creative_designer"
         or (n.get("name") or "").lower() == "jordan"),
        None,
    )
    if not jordan:
        print("LIVE CHAT SKIP: no Jordan on", co.get("name"))
        return
    print(f"chat company={co.get('name')!r} jordan={jordan.get('name')} id={jordan.get('id')}")
    agent = agent_for(cid, jordan)
    assert isinstance(agent, CreativeDesigner)
    payload, action = agent._direct_creative({
        "content": "7 agents live. Each has a contract id, an endpoint, and a price.",
        "platform": "linkedin",
    })
    print(json.dumps({k: payload.get(k) for k in (
        "success", "visual_idea", "asset_need", "direction", "composition_params",
        "error")}, indent=2, default=str))
    assert payload.get("success")
    assert set(payload) >= {"visual_idea", "asset_need", "direction", "composition_params"}
    assert action.get("type") == "creative_directed"
    print("LIVE CHAT TOOL OK", payload.get("direction"))


def main():
    step = (sys.argv[1] if len(sys.argv) > 1 else "director").strip().lower()
    fn = {
        "director": test_director,
        "resolver": test_resolver,
        "composition": test_composition,
        "photo": test_photo,
        "qa": test_qa,
        "chat": test_chat,
    }.get(step)
    if not fn:
        print("usage: live_jordan_pipeline.py [director|resolver|composition|photo|qa|chat]")
        sys.exit(2)
    fn()


if __name__ == "__main__":
    main()
