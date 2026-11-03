"""The homepage's "add your website" preview - the one thing a visitor sees before signing up."""

import threading
import time

from fastapi import APIRouter, Body, Request

from app.core.response import success, error
from app.services.company import site_preview_service as sp
from app.services.company import site_prospects

router = APIRouter(prefix="/site-preview", tags=["site-preview"])

# Anyone on the internet can call this and each fresh site costs a page read and a model
# call, so two ceilings: per visitor, and for everyone together. The global one is what
# bounds the bill - a spoofed address gets past the first, never the second. A site
# already read today comes from the cache and counts against neither.
# Room for a few sites and a few goals on each - every goal change is its own model call.
_PER_IP_PER_HOUR = 12
_ALL_PER_HOUR = 300
_by_ip: dict[str, list[float]] = {}
_all: list[float] = []
_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    # nginx on the EC2 box appends the address it saw last ($proxy_add_x_forwarded_for);
    # anything before it is whatever the client chose to send. uvicorn itself only ever sees
    # nginx (127.0.0.1).
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[-1].strip()
    return (request.client.host if request.client else "") or "unknown"


def _over_limit(ip: str) -> str | None:
    now = time.time()
    with _lock:
        global _all
        _all = [t for t in _all if now - t < 3600]
        hits = [t for t in _by_ip.get(ip, []) if now - t < 3600]
        if len(hits) >= _PER_IP_PER_HOUR:
            return "You have tried a few sites already. Sign up to keep going, or try again in an hour."
        if len(_all) >= _ALL_PER_HOUR:
            return "A lot of people are trying this right now. Sign up and Alex will read your site there."
        hits.append(now)
        _by_ip[ip] = hits[-20:]
        _all.append(now)
    return None


@router.post("")
def site_preview(request: Request, body: dict = Body(...)):
    """{"website": "acme.com"} -> what we read, a few checks, and the team's first week."""
    if body.get("company") or body.get("_hp"):            # honeypot - people never fill it
        return error("Could not read that site.", code="BAD_REQUEST", status_code=400)
    host = sp.site_host(str(body.get("website") or ""))
    if not host:
        return error("That does not look like a website address - try yourcompany.com",
                     code="BAD_REQUEST", status_code=400)
    focus = sp.clean_focus(body.get("focus"))
    hit = sp.cached(host, focus)
    if hit:
        return success(data=hit)
    limited = _over_limit(_client_ip(request))
    if limited:
        return error(limited, code="RATE_LIMITED", status_code=429)
    result = sp.preview(host, focus)
    if "error" in result:
        return error(result["error"], code="UNREADABLE", status_code=422)
    return success(data=result)


@router.post("/prospects")
def site_preview_prospects(request: Request, body: dict = Body(...)):
    """{"website", "focus"} -> companies that look like the business's buyers, for a preview
    already open. Counts against the same limits: it is a search and two model calls."""
    host = sp.site_host(str(body.get("website") or ""))
    focus = sp.clean_focus(body.get("focus"))
    if not host or not sp.cached(host, focus):
        return error("Open the preview for this site first.", code="BAD_REQUEST", status_code=400)
    hit = site_prospects.cached_prospects(host, focus)
    if hit:
        return success(data=hit)
    limited = _over_limit(_client_ip(request))
    if limited:
        return error(limited, code="RATE_LIMITED", status_code=429)
    result = site_prospects.prospects(host, focus)
    if "error" in result:
        return error(result["error"], code="BAD_REQUEST", status_code=400)
    return success(data=result)
