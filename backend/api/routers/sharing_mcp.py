"""MCP preferences for the desktop sharing controls."""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from api.dependencies import require_loopback
from core.browser_guard import reject_cross_site_get
from services import mcp_sharing, network_share, tailscale

router = APIRouter(prefix="/system/sharing", dependencies=[Depends(require_loopback)])
logger = logging.getLogger("omnivoice.api")


class SharingMcpBody(BaseModel):
    lan_share: bool | None = None
    tailscale_serve: bool | None = None


@router.get("/mcp", dependencies=[Depends(reject_cross_site_get)])
def get_sharing_mcp():
    """Return whether MCP is offered through each share."""
    return {
        "lan_share": mcp_sharing.lan_enabled(),
        "tailscale_serve": mcp_sharing.tailscale_enabled(),
    }


@router.put("/mcp")
async def set_sharing_mcp(body: SharingMcpBody, request: Request):
    """Save MCP sharing preferences and apply them to active shares."""
    try:
        if body.lan_share is not None:
            await network_share.set_mcp_offer(request.app, body.lan_share)
        if body.tailscale_serve is not None:
            await asyncio.to_thread(tailscale.set_mcp_offer, request.app, body.tailscale_serve)
    except Exception:
        logger.exception("Could not save MCP sharing preferences")
        raise HTTPException(status_code=500, detail="Failed to persist setting") from None
    return get_sharing_mcp()
