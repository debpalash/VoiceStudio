"""Settings for sharing on launch and offering MCP on active shares."""
import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictBool

from api.dependencies import _delegated_presents_admin_credential, has_direct_desktop_authority, require_loopback
from core import prefs
from core.browser_guard import reject_cross_site_get
from core.failure import reraise_disk_full
from services import mcp_sharing, network_share, tailscale

logger = logging.getLogger("omnivoice.api")
router = APIRouter(dependencies=[Depends(require_loopback)])

AUTO_ENABLE_LAN_PREF = "auto_enable_lan_share"
AUTO_ENABLE_TAILSCALE_PREF = "auto_enable_tailscale_serve"


class _SharingAutoEnableBody(BaseModel):
    lan_share: Optional[bool] = None
    tailscale_serve: Optional[bool] = None


def _sharing_auto_enable_state() -> dict:
    return {
        "lan_share": bool(prefs.get(AUTO_ENABLE_LAN_PREF, False)),
        "tailscale_serve": bool(prefs.get(AUTO_ENABLE_TAILSCALE_PREF, False)),
    }


@router.get(
    "/system/sharing/auto-enable",
    dependencies=[Depends(reject_cross_site_get)],
)
def get_sharing_auto_enable():
    """Whether LAN sharing and/or Tailscale serve auto-enable on startup."""
    return _sharing_auto_enable_state()


@router.put("/system/sharing/auto-enable")
def set_sharing_auto_enable(body: _SharingAutoEnableBody):
    """Persist startup auto-enable preferences for LAN sharing and Tailscale serve."""
    try:
        if body.lan_share is not None:
            prefs.set_(AUTO_ENABLE_LAN_PREF, bool(body.lan_share))
        if body.tailscale_serve is not None:
            prefs.set_(AUTO_ENABLE_TAILSCALE_PREF, bool(body.tailscale_serve))
    except Exception as exc:
        reraise_disk_full(exc)
        logger.exception("set_sharing_auto_enable failed")
        raise HTTPException(status_code=500, detail="Failed to persist setting")
    return _sharing_auto_enable_state()


class SharingMcpBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lan_share: StrictBool | None = None
    tailscale_serve: StrictBool | None = None


@router.get("/system/sharing/mcp", dependencies=[Depends(reject_cross_site_get)])
def get_sharing_mcp(request: Request) -> dict[str, bool]:
    """Report effective choices, including pre-existing Tailscale opt-ins."""
    return {
        "lan_share": mcp_sharing.lan_enabled(),
        "tailscale_serve": mcp_sharing.tailscale_enabled(
            manual=getattr(request.app.state, "mcp_manual_tailnet", False)
        ),
    }


def serve_unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail="Tailscale Serve status unavailable", headers={"Retry-After": "2"})


def tailscale_status() -> dict:
    st = tailscale.status()
    if st.get("unavailable"):
        raise serve_unavailable()
    dns = st.get("magic_dns_name", "") if st.get("running") else ""
    st["serving_url"] = tailscale.serving_url(dns, unavailable=None)
    if st["serving_url"] is None:
        raise serve_unavailable()
    return st


@router.put("/system/sharing/mcp")
async def set_sharing_mcp(body: SharingMcpBody, request: Request) -> dict[str, bool]:
    """Change MCP availability without restarting either web share."""
    # A tailnet proxy can also have a loopback peer.
    if not has_direct_desktop_authority(request) and not _delegated_presents_admin_credential(request):
        raise HTTPException(status_code=403, detail="Desktop or administrator credential required")
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="Missing sharing preference")
    try:
        if "tailscale_serve" in changes:
            if not await asyncio.to_thread(tailscale.refresh_mcp_hosts, request.app, changes=changes):
                raise serve_unavailable()
        else:
            await asyncio.to_thread(prefs.update_mapping, "mcp_sharing", changes)
    except HTTPException:
        raise
    except Exception as exc:
        reraise_disk_full(exc)
        logger.exception("Could not save MCP sharing preferences")
        raise HTTPException(status_code=500, detail="Failed to persist setting") from None
    if "lan_share" in changes:
        await network_share.refresh_mcp_hosts(request.app)
    return get_sharing_mcp(request)
