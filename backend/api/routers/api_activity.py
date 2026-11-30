"""Administrator-only, session-scoped speech API activity."""
from fastapi import APIRouter, Depends, Request

from api.dependencies import require_admin_action, require_admin_diagnostics
from core.api_activity import store

router = APIRouter()


async def _require_clear_access(request: Request) -> None:
    # This gate performs no I/O; diagnostics must not wait for HTTP workers.
    require_admin_action(request)


@router.get("/system/api-activity", dependencies=[Depends(require_admin_diagnostics)], include_in_schema=False)
async def api_activity():
    return store.snapshot()


@router.delete("/system/api-activity", dependencies=[Depends(_require_clear_access)], include_in_schema=False)
async def clear_api_activity():
    return {"cleared": store.clear_finished()}
