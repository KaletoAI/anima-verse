"""Diary routes — timeline / daily diary API.

The diary is generated on demand from existing data sources, not stored in
real time. The Generate button rebuilds the view.

**Days are GAME days.** Every ``date`` in and out of these routes is a game-day
key (``Y0002-D109``), and the server ships the readable ``date_label`` next to
it — the client renders, it never computes the world calendar.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from typing import Any, Dict, List, Optional

from app.core.auth_dependency import require_admin
from app.core.day_consolidation import write_diary_page
from app.core.log import get_logger
from app.core.variant_gate import active_character
from app.models.diary import (
    day_label,
    generate_for_day,
    get_available_dates_fast,
    has_daily_summary,
    build_daily_summary_input,
    resolve_day_key,
    diary_source_types,
    diary_source_icons,
    delete_source_entry)

logger = get_logger("diary_route")

router = APIRouter(prefix="/diary", tags=["diary"])


@router.get("/{user_id}/{character_name}")
def get_diary_entries(character_name: str,
    type: Optional[str] = None,
    date: Optional[str] = None,
    lang: str = "en",
    limit: int = 100,
    offset: int = 0) -> Dict[str, Any]:
    """Get diary entries for a character, generated from all sources.

    Query params:
        type:   filter by entry type
        date:   game day key (``Y0002-D109``) or "all"; default today
        lang:   language for the rendered date label
        limit:  max entries
        offset: pagination offset

    The response echoes the resolved ``date`` (a day key) plus its
    ``date_label``; for "all" both stay empty.
    """
    if not date or date == "all":
        # All days: aggregate every day that has data
        all_days = get_available_dates_fast(character_name)
        entries = []
        for d in all_days:
            entries.extend(generate_for_day(character_name, d))
        day_key = ""
    else:
        day_key = resolve_day_key(date)
        entries = generate_for_day(character_name, day_key)

    if type:
        entries = [e for e in entries if e.get("type") == type]

    # Newest first — sorted deterministically by timestamp (also across days).
    entries.sort(key=lambda e: e.get("timestamp", "") or "", reverse=True)

    return {
        "entries": entries[offset:offset + limit],
        "date": day_key,
        "date_label": day_label(day_key, lang) if day_key else "",
        "types": diary_source_types(),
        "icons": diary_source_icons(),
    }


@router.get("/{user_id}/{character_name}/dates")
def get_diary_dates(character_name: str, lang: str = "en") -> List[Dict[str, str]]:
    """Game days that have data (newest first), each with its world label."""
    return [{"date": key, "date_label": day_label(key, lang)}
            for key in get_available_dates_fast(character_name)]


@router.post("/{user_id}/{character_name}/summary", dependencies=[Depends(active_character)])
async def generate_daily_summary(character_name: str, request: Request
) -> Dict[str, Any]:
    """Generate a daily summary (LLM diary entry) in the background.

    Body: ``{"date": "Y0002-D109"}`` (optional, defaults to today's game day)
    Returns immediately — the summary appears on the next panel refresh.
    """
    data = await request.json()
    day_key = resolve_day_key(data.get("date"))

    if has_daily_summary(character_name, day_key):
        raise HTTPException(status_code=409, detail="Diary entry already exists")

    day_text = build_daily_summary_input(character_name, day_key)
    if not day_text:
        raise HTTPException(status_code=404, detail="No events for this day")

    import asyncio
    asyncio.get_event_loop().run_in_executor(
        None, write_diary_page, character_name, day_key, day_text)

    return {"status": "generating", "date": day_key,
            "date_label": day_label(day_key)}


@router.delete("/{user_id}/{character_name}/entries/{entry_id}",
               dependencies=[Depends(require_admin)])
def delete_diary_entry(character_name: str, entry_id: str) -> Dict[str, str]:
    """Delete a source entry, if supported, as an administrator."""
    try:
        deleted = delete_source_entry(character_name, entry_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Diary source not found")
    except PermissionError:
        raise HTTPException(status_code=405, detail="Diary source does not support deletion")
    if not deleted:
        raise HTTPException(status_code=404, detail="Diary entry not found")
    return {"deleted": entry_id}
