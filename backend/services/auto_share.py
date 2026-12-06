"""Opt-in auto-enable of LAN sharing and Tailscale serve at startup.

Both default OFF: the backend stays loopback-only unless the user turned a
toggle on in Settings -> Sharing & Remote Access. Applied best-effort after
deferred startup; a failure is logged with its reason and the backend simply
stays loopback-only (never fatal).
"""
import asyncio
import logging
from typing import Any

from core import prefs

logger = logging.getLogger("omnivoice.auto_share")

LAN_PREF = "sharing.auto_enable_lan"
TAILSCALE_PREF = "sharing.auto_enable_tailscale"


def settings() -> dict[str, bool]:
    return {
        "lan": prefs.get(LAN_PREF, False) is True,
        "tailscale": prefs.get(TAILSCALE_PREF, False) is True,
    }


async def apply(app: Any) -> None:
    """Enable whatever the user opted into; never raises."""
    wanted = settings()
    if wanted["lan"]:
        from services import network_share

        try:
            st = await network_share.enable(app)
            logger.info("Auto-enabled LAN sharing on port %s", st.share_port)
        except Exception as exc:  # noqa: BLE001 - best-effort, stay loopback-only
            state = "still listening" if network_share.get_state().enabled else "not enabled"
            logger.warning("Auto-enable LAN sharing failed (%s); %s", exc, state)
    if wanted["tailscale"]:
        try:
            from services import tailscale

            result = await asyncio.to_thread(tailscale.serve_enable)
            if result.get("ok"):
                logger.info("Auto-enabled Tailscale serve")
            else:
                logger.warning(
                    "Auto-enable Tailscale serve failed (%s); not enabled",
                    result.get("error") or "unknown",
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Auto-enable Tailscale serve failed (%s); not enabled", exc)
