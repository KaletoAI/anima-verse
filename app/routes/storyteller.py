"""Routes for the per-world Storyteller configuration.

Single JSON config that controls which skills the act-skill pipeline may
trigger, in which chat mode the StreamingAgent runs, and which LLM-task
is routed. Edited from the Game-Admin "Storyteller" tab. Admin-only.
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from app.core.auth_dependency import require_admin
from app.models.storyteller import (
    get_storyteller_config, list_skills, save_storyteller_config,
)

router = APIRouter(prefix="/admin/storyteller", tags=["storyteller"],
                   dependencies=[Depends(require_admin)])


@router.get("/config")
def get_config_route():
    """Return the current storyteller config plus every offerable skill
    with its label and hint (``[{id, label, hint}]``, English)."""
    return {
        "config": get_storyteller_config(),
        "skills": list_skills(),
    }


@router.put("/config")
async def save_config_route(request: Request):
    """Persist the storyteller config. Body shape matches ``get_storyteller_config``.
    Fields are normalised (unknown skill keys dropped, invalid modes
    coerced to the default ``rp_first``).
    """
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_save_config_route_sync, body)


def _save_config_route_sync(body):
    """The blocking body of ``save_config_route`` — runs in the threadpool."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object")
    saved = save_storyteller_config(body)
    return {"config": saved, "skills": list_skills()}
