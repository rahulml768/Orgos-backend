"""Sprout-shaped community inbox — safe / escalate / ignore, not a count.

The daily sweep already classified comments. Chat used to return answered=N
and a needs_you sample, drop ignored items, and let Alex dump the rest as
prose. This keeps every item in a bucket the founder can scan, gates every
draft the same way a single community_reply is gated, and never invents a
comment when nothing is connected.
"""
from __future__ import annotations

from app.agents.marketing.reply_claims import gate_community_reply

_PER_BUCKET = 8


def _comment(item: dict) -> str:
    return str(item.get("comment") or item.get("text") or "").strip()


def _tags(item: dict) -> list[str]:
    raw = item.get("tags") or []
    if isinstance(raw, str):
        return [raw]
    return [str(t) for t in raw if t]


def _row(item: dict, bucket: str, sources: str, *, posted: bool = False) -> dict:
    comment = _comment(item)
    reply = str(item.get("reply") or "").strip()
    gated, check, why = gate_community_reply(comment, reply, sources) if reply else ("", False, "")
    reason = str(item.get("reason") or why or "").strip()
    return {
        "platform": str(item.get("platform") or "").strip() or "social",
        "kind": str(item.get("kind") or "comment").strip() or "comment",
        "comment": comment[:400],
        "reply": gated[:800],
        "reason": reason[:240],
        "sentiment": str(item.get("sentiment") or "").strip()[:40],
        "tags": _tags(item)[:8],
        "needs_human_check": bool(check),
        "posted": bool(posted),
        "bucket": bucket,
        "on_file": bool(item.get("on_file")),
    }


def _key(item: dict) -> str:
    plat = str(item.get("platform") or "").strip().lower()
    kind = str(item.get("kind") or "comment").strip().lower()
    return f"{plat}|{kind}|{_comment(item)[:80].lower()}"


def combine_comment_and_dm_sweeps(comments: dict | None, dms: dict | None) -> dict:
    """One inbox from the public-comment pass and the Instagram/Facebook DM pass.

    Chat used to run comments only. DMs — where a buyer actually types an email —
    sat in the daily heartbeat and never reached the founder from a sweep ask.
    LinkedIn is not in the DM pass: it has no messaging API.
    """
    def tag(items, kind: str) -> list[dict]:
        out: list[dict] = []
        for i in items or []:
            if isinstance(i, dict):
                out.append({**i, "kind": i.get("kind") or kind})
        return out

    comments = comments if isinstance(comments, dict) else {}
    dms = dms if isinstance(dms, dict) else {}
    skipped: list[str] = []
    for p in list(comments.get("not_connected") or []) + list(dms.get("not_connected") or []):
        s = str(p).strip()
        if s and s not in skipped:
            skipped.append(s)
    return {
        "replied": tag(comments.get("replied"), "comment") + tag(dms.get("replied"), "dm"),
        "waiting": tag(comments.get("waiting"), "comment") + tag(dms.get("waiting"), "dm"),
        "spam": tag(comments.get("spam"), "comment") + tag(dms.get("spam"), "dm"),
        "ignored": tag(comments.get("ignored"), "comment") + tag(dms.get("ignored"), "dm"),
        "dms_sent": list(comments.get("dms_sent") or []) + list(dms.get("dms_sent") or []),
        "not_connected": skipped,
    }


def inbox_from_sweep(out: dict | None, *, sources: str = "",
                     pending: list | None = None) -> dict:
    """Bucket a sweep (and waiting-on-file drafts) into the three inbox columns."""
    out = out if isinstance(out, dict) else {}
    seen: set[str] = set()
    safe: list[dict] = []
    escalate: list[dict] = []
    ignore: list[dict] = []

    def add(item: dict, bucket: str, *, posted: bool = False) -> None:
        if not isinstance(item, dict):
            return
        k = _key(item)
        if k in seen:
            return
        seen.add(k)
        row = _row(item, bucket, sources, posted=posted)
        if bucket == "safe":
            safe.append(row)
        elif bucket == "escalate":
            escalate.append(row)
        else:
            ignore.append(row)

    for r in out.get("replied") or []:
        add(r, "safe", posted=True)
    for w in out.get("waiting") or []:
        if not isinstance(w, dict):
            continue
        if w.get("safe") is True:
            add(w, "safe", posted=False)
        else:
            add(w, "escalate", posted=False)
    for s in out.get("spam") or []:
        add(s, "ignore")
    for i in out.get("ignored") or []:
        add(i, "ignore")

    for p in pending or []:
        if not isinstance(p, dict):
            continue
        tags = [t.lower() for t in _tags(p)]
        item = {**p, "on_file": True, "comment": p.get("text") or p.get("comment") or ""}
        if "spam" in tags:
            add(item, "ignore")
        else:
            add(item, "escalate")

    return {
        "safe": safe[:_PER_BUCKET],
        "escalate": escalate[:_PER_BUCKET],
        "ignore": ignore[:_PER_BUCKET],
        "not_connected": [str(p) for p in (out.get("not_connected") or []) if p],
        "posted": sum(1 for r in safe if r.get("posted")),
        "drafts": sum(1 for r in safe if not r.get("posted")),
    }


def format_community_inbox_card(inbox: dict | None) -> str:
    inbox = inbox if isinstance(inbox, dict) else {}
    safe = inbox.get("safe") or []
    escalate = inbox.get("escalate") or []
    ignore = inbox.get("ignore") or []
    skipped = inbox.get("not_connected") or []
    lines = [
        "Community inbox — nothing new was posted from chat.",
        "",
        f"Safe ({len(safe)}): draft ready — still needs a glance before it goes live",
        f"Escalate ({len(escalate)}): needs you",
        f"Ignore ({len(ignore)}): spam / no reply",
    ]
    if skipped:
        lines += [
            "",
            "Not connected: " + ", ".join(skipped)
            + " — nothing new can arrive from those until you connect. "
            "Comments already on file (if any) are in the buckets above.",
        ]
    if not safe and not escalate and not ignore:
        if skipped:
            lines += ["", "Inbox is empty. Unconnected is not the same as a quiet week "
                      "— connect a platform, or this is genuinely nothing on file."]
        else:
            lines += ["", "Inbox is empty — no new comments or DMs this pass."]
    return "\n".join(lines)


def harvest_community_inbox(result: dict | None) -> dict | None:
    """The shaped inbox on Quinn's sweep action, if one ran."""
    if not isinstance(result, dict):
        return None
    found: dict | None = None

    def walk(actions, delegations) -> None:
        nonlocal found
        if found is not None:
            return
        for a in actions or []:
            if not isinstance(a, dict):
                continue
            inbox = a.get("community_inbox")
            if isinstance(inbox, dict) and (
                "safe" in inbox or "escalate" in inbox or "ignore" in inbox
                or a.get("type") == "community_sweep"
            ):
                found = {
                    "safe": list(inbox.get("safe") or []),
                    "escalate": list(inbox.get("escalate") or []),
                    "ignore": list(inbox.get("ignore") or []),
                    "not_connected": list(inbox.get("not_connected") or []),
                    "posted": int(inbox.get("posted") or 0),
                    "drafts": int(inbox.get("drafts") or 0),
                }
                return
        for d in delegations or []:
            if isinstance(d, dict):
                walk(d.get("actions"), d.get("delegations"))

    walk(result.get("actions"), result.get("delegations"))
    return found


def community_inbox_card_from_actions(actions: list) -> str | None:
    """Alex must not rewrite the inbox into a spreadsheet or invented comments."""
    for a in actions or []:
        if not isinstance(a, dict):
            continue
        inbox = a.get("community_inbox")
        if isinstance(inbox, dict) and (
            "safe" in inbox or "escalate" in inbox or "ignore" in inbox
        ):
            return format_community_inbox_card(inbox)
    return None
