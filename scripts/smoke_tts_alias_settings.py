"""Smoke: TTS alias settings — the hub alias list, the extra_aliases migration
and the schema of the two alias fields.

Usage:
    ./.venv/bin/python scripts/smoke_tts_alias_settings.py

No network: requests.get is replaced by a fake /v1/models body.

Expected values, derived by hand from the classification rule
(_classify_tts_entry): an entry with a task is TTS only when task == "tts";
local = the explicit "local" bool, else owned_by == "ai-hub (tts)". Entries
without a task count as local TTS when owned_by == "ai-hub (tts)", as cloud TTS
when the owner is venice.ai/wiro/lulabs and the id looks like TTS and is not
e.g. a whisper model.

Body (in this order):
  zeta-local      task tts, local True             -> local
  Alpha-Local     task tts, owned_by ai-hub (tts)  -> local (no local field)
  wiro/b-tts      task tts, local False            -> cloud
  chat-model      task None, owned_by openrouter   -> not TTS
  wiro/openai/whisper-large  no task, wiro         -> not TTS (whisper)
  venice.ai/tts-kokoro       no task, venice.ai    -> cloud
  music-gen       task music, local True           -> not TTS
  zeta-local again (duplicate)                     -> dropped

list_ai_hub_tts_aliases sorts local first, then id case-insensitive:
  Alpha-Local, zeta-local, venice.ai/tts-kokoro, wiro/b-tts
discover_ai_hub_tts(include_cloud=True) asks a schema for exactly these four;
with include_cloud=False only for the two local ones.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import tts_ai_hub  # noqa: E402
from app.core.config import _migrate_tts_extra_aliases  # noqa: E402
from app.core.config_schema import SECTIONS  # noqa: E402

FAILS = []


def check(name, got, want):
    if got == want:
        print(f"OK   {name}")
    else:
        FAILS.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")


BODY = {"data": [
    {"id": "zeta-local", "task": "tts", "local": True, "owned_by": "x"},
    {"id": "Alpha-Local", "task": "tts", "owned_by": "ai-hub (tts)"},
    {"id": "wiro/b-tts", "task": "tts", "local": False, "owned_by": "wiro"},
    {"id": "chat-model", "task": None, "owned_by": "openrouter"},
    {"id": "wiro/openai/whisper-large", "owned_by": "wiro"},
    {"id": "venice.ai/tts-kokoro", "owned_by": "venice.ai"},
    {"id": "music-gen", "task": "music", "local": True},
    {"id": "zeta-local", "task": "tts", "local": True, "owned_by": "x"},
]}


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.content = b"{}"

    def json(self):
        return self._body


SCHEMA_CALLS = []


def fake_get(url, headers=None, timeout=None):
    if url.endswith("/v1/models"):
        return _Resp(200, BODY)
    SCHEMA_CALLS.append(url.split("/v1/generations/")[1].rsplit("/schema", 1)[0])
    return _Resp(404, {})


tts_ai_hub.requests.get = fake_get

ok, aliases = tts_ai_hub.list_ai_hub_tts_aliases("http://hub", "k")
check("list reachable", ok, True)
check("list ids", [a["id"] for a in aliases],
      ["Alpha-Local", "zeta-local", "venice.ai/tts-kokoro", "wiro/b-tts"])
check("list local flags", [a["local"] for a in aliases], [True, True, False, False])
check("list no schema requests", SCHEMA_CALLS, [])
check("list empty url", tts_ai_hub.list_ai_hub_tts_aliases(""), (False, []))

SCHEMA_CALLS.clear()
tts_ai_hub.discover_ai_hub_tts("http://hub", "k", include_cloud=True)
check("discover asks the same aliases", sorted(SCHEMA_CALLS, key=str.lower),
      sorted([a["id"] for a in aliases], key=str.lower))
SCHEMA_CALLS.clear()
tts_ai_hub.discover_ai_hub_tts("http://hub", "k", include_cloud=False)
check("discover without cloud", sorted(SCHEMA_CALLS), ["Alpha-Local", "zeta-local"])

cfg = {"tts": {"ai_hub": {"extra_aliases": "a, b,,c "}}}
check("migrate string", (_migrate_tts_extra_aliases(cfg), cfg["tts"]["ai_hub"]["extra_aliases"]),
      (True, ["a", "b", "c"]))
check("migrate idempotent", _migrate_tts_extra_aliases(cfg), False)
cfg = {"tts": {"ai_hub": {"extra_aliases": " , "}}}
check("migrate empty removes key", (_migrate_tts_extra_aliases(cfg), cfg["tts"]["ai_hub"]), (True, {}))
check("migrate no tts", _migrate_tts_extra_aliases({}), False)

fields = SECTIONS["tts"]["subsections"]["ai_hub"]["fields"]
check("default_alias field", (fields["default_alias"]["type"], fields["default_alias"]["default"]),
      ("tts_alias_select", ""))
check("extra_aliases field", (fields["extra_aliases"]["type"], fields["extra_aliases"]["default"]),
      ("tts_alias_list", []))

print("ALL OK" if not FAILS else f"{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
