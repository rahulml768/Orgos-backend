"""
Assets API - list, search, and serve generated creative assets.
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pathlib import Path

from app.core.dependencies import get_current_user_with_session
from app.services.content.asset_generation_service import AssetGenerationService
from app.core.logger import get_logger

log = get_logger(__name__)
router = APIRouter(prefix="/assets", tags=["assets"])


@router.get("")
def list_assets(
    platform: str = Query(default="", description="Filter by platform"),
    asset_type: str = Query(default="", description="Filter by type: image, video_brief, carousel"),
    query: str = Query(default="", description="Search prompt text"),
    limit: int = Query(default=20, ge=1, le=100),
    user=Depends(get_current_user_with_session),
):
    """List creative assets for the user's company."""
    company_id = user["session"].get("active_company_id")
    if not company_id:
        raise HTTPException(400, "No company associated")

    svc = AssetGenerationService()
    assets = svc.find_assets(
        company_id,
        query=query,
        platform=platform,
        asset_type=asset_type,
        limit=limit,
    )
    for asset in assets:
        asset["url"] = f"/api/v1/assets/{asset['id']}/file"

    return {"assets": assets, "total": len(assets)}


@router.get("/{asset_id}")
def get_asset(asset_id: str, user=Depends(get_current_user_with_session)):
    """Get asset metadata by ID."""
    svc = AssetGenerationService()
    asset = svc.get_asset(asset_id)
    if not asset:
        raise HTTPException(404, "Asset not found")
    company_id = user["session"].get("active_company_id")
    if asset.get("company_id") != company_id:
        raise HTTPException(403, "Access denied")
    asset["url"] = f"/api/v1/assets/{asset_id}/file"
    return asset


@router.get("/{asset_id}/file")
def serve_asset_file(asset_id: str, user=Depends(get_current_user_with_session)):
    """Serve the actual asset file (image/json)."""
    svc = AssetGenerationService()
    asset = svc.get_asset(asset_id)
    if not asset:
        raise HTTPException(404, "Asset not found")
    company_id = user["session"].get("active_company_id")
    if asset.get("company_id") != company_id:
        raise HTTPException(403, "Access denied")

    file_path = Path(asset.get("file_path", ""))
    if not file_path.exists():
        raise HTTPException(404, "File not found on disk")

    media_type = "image/png"
    if file_path.suffix == ".json":
        media_type = "application/json"
    elif file_path.suffix == ".jpg":
        media_type = "image/jpeg"

    svc.increment_reuse(asset_id)
    return FileResponse(file_path, media_type=media_type)
