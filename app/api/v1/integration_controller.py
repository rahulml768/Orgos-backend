from fastapi import APIRouter, Depends, Body, Request
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success
from app.core.logger import get_logger
from app.core.exceptions import AppException

router = APIRouter(prefix="/integrations", tags=["integrations"])
log = get_logger(__name__)


@router.get("/catalog")
async def get_integration_catalog():
    """Connector metadata (names, icons). Actions are loaded per-provider."""
    return success(data=container.integration.get_catalog())


@router.get("/{provider}/actions")
async def get_provider_actions(provider: str):
    """List actions for a connector - fetched from Pipedream with static fallback."""
    actions = await container.integration.list_provider_actions(provider)
    return success(data=actions)


@router.get("/google-ads/authorize")
async def google_ads_authorize(auth: dict = Depends(get_current_user_with_session)):
    """Start Google Ads consent. Google Ads is the one provider we authorise ourselves:
    its developer token is rejected unless the OAuth client sits in the same Cloud
    project, which rules out Pipedream's client."""
    from app.services.analytics.google_ads_oauth_service import (
        GoogleAdsOAuthService, STATE_COOKIE, STATE_TTL, COOKIE_PATH, COOKIE_SECURE, COOKIE_SAMESITE,
    )
    company_id = auth["session"]["active_company_id"]
    if not company_id:
        raise AppException(400, "NO_WORKSPACE", "No active workspace")
    svc = GoogleAdsOAuthService()
    if not svc.configured():
        raise AppException(400, "NOT_CONFIGURED",
                           "Google Ads OAuth client is not configured on the server "
                           "(GOOGLE_ADS_CLIENT_ID / GOOGLE_ADS_CLIENT_SECRET).")
    url, verifier = svc.begin_authorization(company_id)
    response = success(data={"authorize_url": url})
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(STATE_COOKIE, verifier, max_age=STATE_TTL, path=COOKIE_PATH,
                        secure=COOKIE_SECURE, httponly=True, samesite=COOKIE_SAMESITE)
    return response


@router.get("/google-ads/callback")
async def google_ads_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """Verify the signed workspace and initiating browser before exchanging a code."""
    from html import escape
    from fastapi.responses import HTMLResponse
    from app.services.analytics.google_ads_oauth_service import (
        GoogleAdsOAuthService, STATE_COOKIE, COOKIE_PATH, COOKIE_SECURE, COOKIE_SAMESITE,
    )
    from app.core.config import FRONTEND_URL

    def page(title: str, detail: str, status_code: int = 400) -> HTMLResponse:
        response = HTMLResponse(
            f"<html><body style='font-family:system-ui;padding:40px;max-width:32rem'>"
            f"<h2>{escape(title)}</h2><p>{escape(str(detail))}</p>"
            f"<p><a href='{escape(FRONTEND_URL, quote=True)}/integrations'>Back to Agentra</a></p></body></html>",
            status_code=status_code,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                     "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'"},
        )
        response.delete_cookie(STATE_COOKIE, path=COOKIE_PATH, secure=COOKIE_SECURE,
                               httponly=True, samesite=COOKIE_SAMESITE)
        return response

    svc = GoogleAdsOAuthService()
    verifier = request.cookies.get(STATE_COOKIE, "")
    try:
        company_id = svc.validate_state(state, verifier)
    except ValueError as exc:
        return page("Google Ads not connected", str(exc))
    if error:
        return page("Google Ads not connected", f"Google returned: {error}")
    if not code:
        return page("Google Ads not connected", "Missing authorisation code.")

    try:
        result = await svc.exchange_code(company_id, code, code_verifier=verifier)
    except Exception:
        log.warning("Google Ads connection could not be saved")
        return page("Google Ads not connected", "Could not save the connection. Please try again.", 503)
    if not result.get("success"):
        return page("Google Ads not connected", result.get("error", "Token exchange failed."))
    return page("Google Ads connected ✅",
                "Agentra can now read campaign performance and pause campaigns that breach "
                "your safety limits.", 200)


@router.get("/google-site-data/authorize")
async def google_site_data_authorize(auth: dict = Depends(get_current_user_with_session)):
    """Start Google consent for Analytics and Search Console together, on our own client."""
    from app.services.analytics import google_site_data_oauth_service as sd
    company_id = auth["session"]["active_company_id"]
    if not company_id:
        raise AppException(400, "NO_WORKSPACE", "No active workspace")
    if not sd.configured():
        raise AppException(400, "NOT_CONFIGURED",
                           "Google Analytics / Search Console OAuth is not switched on "
                           "(GOOGLE_SITE_DATA_REDIRECT_URI).")
    url, verifier = sd.GoogleSiteDataOAuthService().begin_authorization(company_id)
    response = success(data={"authorize_url": url})
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(sd.STATE_COOKIE, verifier, max_age=sd.STATE_TTL, path=sd.COOKIE_PATH,
                        secure=sd.COOKIE_SECURE, httponly=True, samesite=sd.COOKIE_SAMESITE)
    return response


@router.get("/google-site-data/callback")
async def google_site_data_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """Verify the signed workspace and the browser that started it, exchange the code, and
    send the founder back to the app."""
    from html import escape
    from fastapi.responses import HTMLResponse, RedirectResponse
    from app.services.analytics import google_site_data_oauth_service as sd
    from app.core.config import FRONTEND_URL

    def back(ok: bool, detail: str = ""):
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        if ok:
            # Straight back into the app, which re-reads connections and returns them to
            # the chat or page they started from.
            response = RedirectResponse(f"{FRONTEND_URL}/integrations", status_code=302, headers=headers)
        else:
            response = HTMLResponse(
                f"<html><body style='font-family:system-ui;padding:40px;max-width:32rem'>"
                f"<h2>Google not connected</h2><p>{escape(detail)}</p>"
                f"<p><a href='{escape(FRONTEND_URL, quote=True)}/integrations'>Back to "
                f"Agentra</a></p></body></html>", status_code=400,
                headers={**headers, "Content-Security-Policy":
                         "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                         "frame-ancestors 'none'"})
        response.delete_cookie(sd.STATE_COOKIE, path=sd.COOKIE_PATH, secure=sd.COOKIE_SECURE,
                               httponly=True, samesite=sd.COOKIE_SAMESITE)
        return response

    svc = sd.GoogleSiteDataOAuthService()
    verifier = request.cookies.get(sd.STATE_COOKIE, "")
    try:
        company_id = svc.validate_state(state, verifier)
    except ValueError as exc:
        return back(False, str(exc))
    if error:
        return back(False, f"Google returned: {error}")
    if not code:
        return back(False, "Missing authorisation code.")
    try:
        result = await svc.exchange_code(company_id, code, code_verifier=verifier)
    except Exception:
        log.warning("Google Analytics / Search Console connection could not be saved")
        return back(False, "Could not save the connection. Please try again.")
    if not result.get("success"):
        return back(False, result.get("error", "Token exchange failed."))
    try:
        from app.services.integrations.integration_service import _forget_prompt_snapshot
        _forget_prompt_snapshot(company_id)
    except Exception:
        pass
    return back(True)


@router.get("/x/authorize")
async def x_authorize(auth: dict = Depends(get_current_user_with_session)):
    """Start X consent. X is authorised by us and called directly - see XService."""
    from app.services.social.x_service import (
        XService, STATE_COOKIE, STATE_TTL, COOKIE_PATH, COOKIE_SECURE, COOKIE_SAMESITE,
    )
    company_id = auth["session"]["active_company_id"]
    if not company_id:
        raise AppException(400, "NO_WORKSPACE", "No active workspace")
    svc = XService()
    if not svc.configured():
        raise AppException(400, "NOT_CONFIGURED",
                           "X OAuth client is not configured on the server "
                           "(X_CLIENT_ID / X_CLIENT_SECRET).")
    url, verifier = svc.begin_authorization(company_id)
    response = success(data={"authorize_url": url})
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(STATE_COOKIE, verifier, max_age=STATE_TTL, path=COOKIE_PATH,
                        secure=COOKIE_SECURE, httponly=True, samesite=COOKIE_SAMESITE)
    return response


@router.get("/x/callback")
async def x_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """Verify the signed workspace and the initiating browser, then exchange the code and
    send the founder back to the app."""
    from html import escape
    from fastapi.responses import HTMLResponse, RedirectResponse
    from app.services.social.x_service import (
        XService, STATE_COOKIE, COOKIE_PATH, COOKIE_SECURE, COOKIE_SAMESITE,
    )
    from app.core.config import FRONTEND_URL

    def back(status: str, detail: str = ""):
        # Connected: straight back into the app, which reads the new row on load.
        # Failed: a page that SAYS why - the integrations page reads no query string, so
        # a redirect would drop the reason and leave a card that simply is not connected.
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        if status == "connected":
            response = RedirectResponse(f"{FRONTEND_URL}/integrations", status_code=302,
                                        headers=headers)
        else:
            response = HTMLResponse(
                f"<html><body style='font-family:system-ui;padding:40px;max-width:32rem'>"
                f"<h2>X not connected</h2><p>{escape(detail)}</p>"
                f"<p><a href='{escape(FRONTEND_URL, quote=True)}/integrations'>Back to "
                f"Agentra</a></p></body></html>", status_code=400,
                headers={**headers, "Content-Security-Policy":
                         "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                         "frame-ancestors 'none'"})
        response.delete_cookie(STATE_COOKIE, path=COOKIE_PATH, secure=COOKIE_SECURE,
                               httponly=True, samesite=COOKIE_SAMESITE)
        return response

    svc = XService()
    verifier = request.cookies.get(STATE_COOKIE, "")
    try:
        company_id = svc.validate_state(state, verifier)
    except ValueError as exc:
        return back("error", str(exc))
    if error:
        return back("error", f"X returned: {error}")
    if not code:
        return back("error", "Missing authorisation code.")
    try:
        result = await svc.exchange_code(company_id, code, code_verifier=verifier)
    except Exception:
        log.warning("X connection could not be saved")
        return back("error", "Could not save the connection. Please try again.")
    if not result.get("success"):
        return back("error", result.get("error", "Token exchange failed."))
    return back("connected")


@router.get("/google-calendar/authorize")
async def google_calendar_authorize(auth: dict = Depends(get_current_user_with_session)):
    """Start Google Calendar consent.

    Authorised by us rather than through Pipedream because a Meet link only exists if the
    event is created with conferenceData in the same request - a prebuilt connector that
    does not expose that field cannot produce one at all.
    """
    from app.services.scheduling.google_calendar_oauth_service import GoogleCalendarOAuthService
    company_id = auth["session"]["active_company_id"]
    if not company_id:
        raise AppException(400, "NO_WORKSPACE", "No active workspace")
    svc = GoogleCalendarOAuthService()
    if not svc.configured():
        # The names here are the ones `configured()` actually reads. They said
        # GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET, which exist nowhere - so the one error
        # message whose whole job is to say what is missing sent people to set two
        # variables that would have changed nothing.
        raise AppException(400, "NOT_CONFIGURED",
                           "Google Calendar OAuth is not configured on the server "
                           "(GOOGLE_CALENDAR_CLIENT_ID / GOOGLE_CALENDAR_CLIENT_SECRET / "
                           "GOOGLE_CALENDAR_REDIRECT_URI).")
    return success(data={"authorize_url": svc.authorize_url(company_id)})


@router.get("/google-calendar/callback")
async def google_calendar_callback(code: str = "", state: str = "", error: str = ""):
    """Google redirects here after consent. `state` carries the company id."""
    from fastapi.responses import HTMLResponse
    from app.services.scheduling.google_calendar_oauth_service import GoogleCalendarOAuthService
    from app.core.config import FRONTEND_URL

    def page(title: str, detail: str) -> HTMLResponse:
        return HTMLResponse(
            f"<html><body style='font-family:system-ui;padding:40px;max-width:32rem'>"
            f"<h2>{title}</h2><p>{detail}</p>"
            f"<p><a href='{FRONTEND_URL}/planner'>Back to your calendar</a></p></body></html>"
        )

    if error:
        return page("Google Calendar not connected", f"Google returned: {error}")
    if not code or not state:
        return page("Google Calendar not connected", "Missing authorisation code.")

    result = await GoogleCalendarOAuthService().exchange_code(state, code)
    if not result.get("success"):
        return page("Google Calendar not connected",
                    result.get("error", "Token exchange failed."))
    account = result.get("account") or "your Google account"
    return page("Google Calendar connected ✅",
                f"Connected as {account}. Your events will appear in the calendar, and "
                "meetings booked here - interviews included - go into Google with a Meet "
                "link and an invitation to everyone on them.")


@router.post("/connect")
async def connect_integration(
    request: Request,
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    if not company_id:
        raise AppException(400, "NO_WORKSPACE", "No active workspace")
    provider = body["provider"]
    log.info(f"Initiating {provider} connect for company {company_id}")
    # Whichever backend new connections use. The response carries `backend` so the
    # frontend knows whether it got a Pipedream SDK token or a URL to redirect to -
    # both are valid answers and they are not interchangeable.
    # Taken from the Origin header, which the browser sets and page script cannot forge -
    # never from the body, where it would be an attacker-controlled redirect target. The
    # config helper checks it against an allowlist regardless.
    origin = (request.headers.get("origin") or "").strip()
    # Where they were when they hit Connect. Validated server-side as a relative path -
    # it comes from the body, so it is the one part of this an attacker could choose.
    result = await container.integration.begin_connect(
        company_id, provider, origin=origin,
        return_to=str(body.get("return_to") or ""))
    return success(data=result)


@router.post("/save")
async def save_integration(
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    saved = container.integration.save_integration(
        company_id=company_id,
        department_id=body.get("department_id"),
        provider=body["provider"],
        account_id=body["account_id"],
        # Echoed back by the connect step. Passed through rather than re-derived so the
        # row records the backend the user ACTUALLY connected through, even if the
        # server's default changed while they were on the OAuth page.
        backend=body.get("backend"),
    )
    log.info(f"Integration saved: {body['provider']} for company {company_id}")

    # ASK THE ACCOUNT WHAT IT MAY POST, now that there is an account to ask. X's limit
    # depends on whether this one is paying, and until it was connected there was no way
    # to know - so the code carried the free number and every writer wrote to it. Fails
    # closed and never raises: a connection must not fail because a limit could not be
    # read. See app/services/social/post_limits.
    if str(body.get("provider") or "").strip().lower() in ("twitter", "x"):
        try:
            from app.services.social.post_limits import apply as detect_post_limit
            found = detect_post_limit(company_id, "twitter")
            saved = {**(saved or {}), "post_char_limit": found.get("limit"),
                     "post_limit_basis": found.get("basis")}
        except Exception as e:
            log.warning(f"post limit detection skipped for {company_id}: {e}")

    return success(data=saved, message="Integration connected")


@router.get("/")
async def get_integrations(auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    integrations = container.integration.get_company_integrations(company_id)
    return success(data=integrations)


@router.get("/{provider}/accounts")
async def get_provider_accounts(
    provider: str,
    auth: dict = Depends(get_current_user_with_session),
):
    """Every account connected for this provider - what a screen showing two needs."""
    company_id = auth["session"]["active_company_id"]
    return success(data=container.integration.get_provider_accounts(company_id, provider))


@router.put("/{provider}/scheduling-autosend")
async def set_scheduling_autosend(
    provider: str,
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """Turn scheduling's send-without-asking on or off for one connected account.

    Its own endpoint rather than a key inside `permissions`, because it is not an action
    permission: it grants one narrow behaviour on one account, and folding it into the
    allow/ask/never map would let a founder set the whole of `gmail-send-email` to Allow
    while believing they had only agreed to scheduling.
    """
    company_id = auth["session"]["active_company_id"]
    account_ref = (body.get("account_ref") or "").strip()
    if not account_ref:
        return success(data=None, message="Which account? This is granted per mailbox.")
    saved = container.integration.set_scheduling_autosend(
        company_id, provider, account_ref, bool(body.get("enabled")))
    if not saved:
        return success(data=None, message="That account isn't connected.")
    state = "on" if body.get("enabled") else "off"
    log.info(f"scheduling autosend {state} for {provider}/{account_ref} ({company_id})")
    return success(data={"account_ref": account_ref,
                         "scheduling_autosend": bool(body.get("enabled"))},
                   message=f"Scheduling emails from {account_ref} now "
                           f"{'send without asking' if body.get('enabled') else 'wait for you'}.")


@router.post("/{provider}/reconcile")
async def reconcile_accounts(
    provider: str,
    auth: dict = Depends(get_current_user_with_session),
):
    """Identify connections whose OAuth finished after they were saved.

    A POST because it writes, and a separate call because it belongs to a moment rather
    than to a page: the founder has just come back from a hosted sign-in, which is the
    only point at which an INITIALIZING connection can have become a real account.
    """
    company_id = auth["session"]["active_company_id"]
    return success(data=container.integration.reconcile_accounts(company_id, provider))


@router.put("/{provider}/primary")
async def set_primary_account(
    provider: str,
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    account_ref = str(body.get("account_ref") or "")
    moved = container.integration.set_primary_account(company_id, provider, account_ref)
    log.info(f"Default {provider} account -> {account_ref} (company {company_id})")
    return success(data={"account_ref": account_ref, "moved": moved},
                   message="Default account updated")


@router.delete("/{provider}")
async def disconnect_integration(
    provider: str,
    account_ref: str | None = None,
    auth: dict = Depends(get_current_user_with_session),
):
    """Disconnect one account, or the whole provider when none is named.

    `account_ref` is optional so every existing caller keeps its meaning - the screens that
    predate multi-account say "disconnect Gmail" and mean all of it.
    """
    company_id = auth["session"]["active_company_id"]
    result = container.integration.disconnect_integration(
        company_id, provider, account_ref)
    if not result:
        return success(message="Integration not found or already disconnected")
    log.info(f"Integration disconnected: {provider} for company {company_id}")
    return success(data=result, message="Integration disconnected")


@router.get("/linkedin/pages")
async def list_linkedin_pages(auth: dict = Depends(get_current_user_with_session)):
    """The company pages this LinkedIn connection may post from, and the one chosen.

    Also the honest test of whether page posting is available at all: LinkedIn only
    answers this when the connection carries organization permission, so a failure here
    is the answer - given before a post is queued rather than after one silently went
    nowhere.
    """
    from app.services.social.linkedin_pages import list_pages, organization_urn

    company_id = auth["session"]["active_company_id"]
    out = list_pages(company_id)
    return success(data={**out, "selected": organization_urn(company_id)})


@router.put("/linkedin/page")
async def choose_linkedin_page(
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """Choose the page to post from, or clear it to post as the person.

    Sent explicitly even when the account administers exactly one page: "you administer
    one page" is a fact about today, and a post that appears under the wrong name has
    been seen by the time anyone notices.
    """
    from app.services.social.linkedin_pages import choose_page

    company_id = auth["session"]["active_company_id"]
    out = choose_page(company_id, body.get("organization_urn"))
    if not out.get("ok"):
        return success(data=out, message=out.get("error") or "could not save")
    log.info(f"LinkedIn author set for company {company_id}: "
             f"{out.get('organization_urn') or 'personal profile'}")
    return success(data=out, message="LinkedIn posting identity saved")


@router.put("/{provider}/permissions")
async def update_action_permissions(
    provider: str,
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    permissions = body.get("permissions") or {}
    saved = container.integration.save_action_permissions(
        company_id=company_id,
        provider=provider,
        permissions=permissions,
    )
    log.info(f"Action permissions updated for {provider} (company {company_id})")
    return success(data=saved, message="Permissions saved")
