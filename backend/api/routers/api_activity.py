"""Administrator-only, session-scoped speech API activity."""
from fastapi import APIRouter, Depends

from api.dependencies import require_admin_action, require_admin_diagnostics
from core.api_activity import store

router = APIRouter()


@router.get("/system/api-activity", dependencies=[Depends(require_admin_diagnostics)], include_in_schema=False)
def api_activity():
    return store.snapshot()


@router.delete("/system/api-activity", dependencies=[Depends(require_admin_action)], include_in_schema=False)
def clear_api_activity():
    return {"cleared": store.clear_finished()}
