from fastapi import APIRouter, Body, Depends, Path, Query

from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error
from app.repositories.blog_repository import BlogRepository

router = APIRouter(prefix="/blog", tags=["blog"])
_blog = BlogRepository()


# ── Public: what the website renders ────────────────────────────────────────
# Only published posts are reachable here. Drafts stay behind auth, or an unfinished
# post is one guessed URL away from being public.

@router.get("/public/{company_id}")
def list_public_posts(
    company_id: str = Path(...),
    limit: int = Query(20, le=50),
):
    return success(data=_blog.list_for_company(company_id, status="published", limit=limit))


@router.get("/public/{company_id}/{slug}")
def get_public_post(company_id: str = Path(...), slug: str = Path(...)):
    post = _blog.get_by_slug(company_id, slug, published_only=True)
    if not post:
        return error("Post not found", code="NOT_FOUND", status_code=404)
    return success(data=post)


# ── Internal: drafts, review, publishing ────────────────────────────────────

@router.get("/")
def list_posts(
    status: str | None = Query(None, description="draft|published|archived"),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    return success(data=_blog.list_for_company(company_id, status=status))


@router.get("/{post_id}")
def get_post(post_id: str = Path(...), auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    post = _blog.get_by_id(post_id, company_id)
    if not post:
        return error("Post not found", code="NOT_FOUND", status_code=404)
    return success(data=post)


@router.patch("/{post_id}")
def update_post(
    post_id: str = Path(...),
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """Edit a draft. Publishing is deliberately NOT here - it goes through approval."""
    company_id = auth["session"]["active_company_id"]
    allowed = {k: v for k, v in body.items() if k in {
        "title", "excerpt", "body_markdown", "meta_description", "keywords",
        "og_image_path", "status",
    }}
    if allowed.get("status") == "published":
        return error("Publishing goes through approval, not a direct edit",
                     code="USE_APPROVAL", status_code=400)
    updated = _blog.update(post_id, company_id, allowed)
    if not updated:
        return error("Post not found", code="NOT_FOUND", status_code=404)
    return success(data=updated)


# ── Landing pages ───────────────────────────────────────────────────────────
# Same publishing discipline as posts: drafts are private, publishing goes through
# approval, and the public route only ever serves what a human has agreed to.

from app.repositories.landing_page_repository import LandingPageRepository  # noqa: E402

_pages = LandingPageRepository()

lp_router = APIRouter(prefix="/pages", tags=["landing-pages"])


@lp_router.get("/public/{company_id}/{slug}")
def get_public_page(company_id: str = Path(...), slug: str = Path(...)):
    page = _pages.get_by_slug(company_id, slug, published_only=True)
    if not page:
        return error("Page not found", code="NOT_FOUND", status_code=404)
    return success(data=page)


@lp_router.get("/")
def list_pages(
    status: str | None = Query(None, description="draft|published|archived"),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    return success(data=_pages.list_for_company(company_id, status=status))


@lp_router.get("/{page_id}")
def get_page(page_id: str = Path(...), auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    page = _pages.get_by_id(page_id, company_id)
    if not page:
        return error("Page not found", code="NOT_FOUND", status_code=404)
    return success(data=page)


@lp_router.patch("/{page_id}")
def update_page(
    page_id: str = Path(...),
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    allowed = {k: v for k, v in body.items() if k in {
        "title", "offer", "content", "form_fields", "goal",
        "meta_description", "og_image_path", "status",
    }}
    if allowed.get("status") == "published":
        return error("Publishing goes through approval, not a direct edit",
                     code="USE_APPROVAL", status_code=400)
    updated = _pages.update(page_id, company_id, allowed)
    if not updated:
        return error("Page not found", code="NOT_FOUND", status_code=404)
    return success(data=updated)


# ── Public images ───────────────────────────────────────────────────────────
# An asset is normally private to the workspace. These routes make exactly one
# image public - the one a PUBLISHED post or page points at - so the picture on a
# live page can load without opening the whole asset library to the internet.

from pathlib import Path as FsPath  # noqa: E402 - aliased: FastAPI's Path is a route param
from fastapi import HTTPException  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402

_STORAGE_ROOT = FsPath(__file__).resolve().parents[3] / "storage"
_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".webp": "image/webp"}


def _serve_referenced_image(company_id: str, rel_path: str | None):
    """Serve a stored image, but only from inside this company's storage folder."""
    if not rel_path:
        raise HTTPException(404, "No image")
    path = (_STORAGE_ROOT.parent / rel_path).resolve()
    company_root = (_STORAGE_ROOT / "assets" / company_id).resolve()
    # The path came from our own DB, but it is still a path - a traversal here would
    # read files the workspace never owned.
    if not str(path).startswith(str(company_root)):
        raise HTTPException(403, "Access denied")
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "Image not found")
    return FileResponse(path, media_type=_IMAGE_TYPES.get(path.suffix.lower(), "image/png"))


@router.get("/public/{company_id}/{slug}/image")
def get_public_post_image(company_id: str = Path(...), slug: str = Path(...)):
    post = _blog.get_by_slug(company_id, slug, published_only=True)
    if not post:
        raise HTTPException(404, "Post not found")
    return _serve_referenced_image(company_id, post.get("og_image_path"))


@lp_router.get("/public/{company_id}/{slug}/image")
def get_public_page_image(company_id: str = Path(...), slug: str = Path(...)):
    page = _pages.get_by_slug(company_id, slug, published_only=True)
    if not page:
        raise HTTPException(404, "Page not found")
    return _serve_referenced_image(company_id, page.get("og_image_path"))
