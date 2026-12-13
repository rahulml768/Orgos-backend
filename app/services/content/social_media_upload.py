"""Getting a generated image somewhere Instagram can actually fetch it.

Jordan generates images and they land on disk, served by an authenticated endpoint. That
is right for the app and useless for publishing: Instagram's media container takes an
`image_url` which META'S OWN SERVERS fetch, with no session and no bearer token. So a post
with a picture was impossible not because nothing drew one, but because nothing could hand
it over.

A SIGNED URL, not a public one. The obvious fix is a public bucket, and it is wrong: every
image a company ever generated would be readable by anyone who guessed a path, forever,
including the ones they drafted and never posted. These links expire, so the window in
which the picture is reachable is the window in which it is being published.

Instagram also has no text-only post. Any Instagram publishing without this is a promise
the API cannot keep - which is why the scheduler now refuses it rather than queueing a
post that can only fail at the last step.
"""

from __future__ import annotations

from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)

#: Where publish-bound images live. Separate from candidate-resumes: different data, and a
#: bucket whose objects are deliberately reachable by an outside server should never be the
#: one holding people's CVs.
BUCKET = "social-media"

#: How long Meta gets to come and fetch it. Long enough for a slow queue, short enough that
#: a leaked link is worth nothing by the time anyone tries it.
SIGNED_URL_TTL_SECONDS = 3600


def _ensure_bucket() -> None:
    """Make the private bucket the first time a picture needs it.

    Nothing ever created it, and the upload's "Bucket not found" was read as "already
    uploaded" - so no post with a picture could be queued or published, and the only error
    anyone saw was "Object not found" from the step after."""
    from app.db.client import supabase
    try:
        if BUCKET not in {getattr(b, "name", None) for b in (supabase.storage.list_buckets() or [])}:
            supabase.storage.create_bucket(BUCKET, options={"public": False})
            log.info(f"created the private {BUCKET} bucket")
    except Exception as e:
        # Another request may have made it first; the retry below finds out.
        log.warning(f"{BUCKET} bucket ensure: {str(e)[:160]}")


def publishable_url(company_id: str, asset_id: str) -> dict:
    """A temporary public URL for one generated image, or why there isn't one.

    Never raises: this sits inside a scheduling call, and an image that could not be
    uploaded must produce a clear refusal rather than a traceback in the middle of a post.
    """
    from app.db.client import supabase

    try:
        from app.services.content.asset_generation_service import AssetGenerationService
        asset = AssetGenerationService().get_asset(asset_id)
    except Exception as e:
        return {"ok": False, "error": f"could not read that asset: {str(e)[:120]}"}

    if not asset:
        return {"ok": False, "error": "no asset with that id"}
    # The company comes from the caller's own workspace, never from the asset - otherwise
    # an id from anywhere would publish anyone's picture.
    if asset.get("company_id") != company_id:
        return {"ok": False, "error": "that asset belongs to another workspace"}

    path = Path(str(asset.get("file_path") or ""))
    if not path.is_file():
        return {"ok": False, "error": "the image file is missing on disk"}

    key = f"{company_id}/{asset_id}{path.suffix or '.png'}"
    try:
        data = path.read_bytes()
        bucket = supabase.storage.from_(BUCKET)
        options = {"content-type": "image/png", "upsert": "true"}
        try:
            bucket.upload(key, data, options)
        except Exception as e:
            if "bucket not found" in str(e).lower():
                _ensure_bucket()
                bucket.upload(key, data, options)
            else:
                # Already there from an earlier attempt - re-signing it is the whole point of
                # a retry, so this is not a failure. If it is not there, signing says so.
                log.info(f"upload of {key} refused, signing what is stored: {str(e)[:160]}")
        signed = bucket.create_signed_url(key, SIGNED_URL_TTL_SECONDS)
    except Exception as e:
        return {"ok": False, "error": f"could not stage the image: {str(e)[:140]}"}

    url = (signed or {}).get("signedURL") or (signed or {}).get("signed_url") or ""
    if not url:
        return {"ok": False, "error": "storage did not return a link"}
    if url.startswith("/"):
        from app.core.config import SUPABASE_URL
        url = SUPABASE_URL.rstrip("/") + url
    return {"ok": True, "url": url, "expires_in": SIGNED_URL_TTL_SECONDS}
