#!/usr/bin/env python3
"""Smoke: the strict adult-age check of world variants (app/core/variant_age.py).

Usage:  PYTHONPATH=. ./.venv/bin/python scripts/smoke_variant_age.py

Throwaway storage (``paths.init(<tmpdir>)`` before any world-DB module), no server, no LLM.

THE SPEC (docs/superpowers/specs/2026-12-23-world-variants-design.md, "Altersprüfung"): an age counts only when it is
a number, or a text that is nothing but one number, and at least 18. Everything else is a refusal; nothing relaxes it.

WHAT FOLLOWS BY HAND
[A] Accepted (refusal ""): 18 -> 18.0, 18.0 -> 18.0, "18" -> 18.0, " 42 " -> 42.0 (outer blanks are no content),
    "18.5" -> 18.5, 300 -> 300.0 (there is no upper limit: elves).
[B] "under 18": 17, "17", 17.9 (not rounded up), "17.9", 0, -20 (a number, and below 18). "17.99999999999999999999" is below
    18 as written, although the nearest float is 18.0: years_of gives the largest float below 18.
[C] "age is not a plain number": "16-17", "18-25" and "18+" (a range), "ca. 20", "zwanzig", "18,5" (a comma is no decimal
    point here), "-20" and "1e3" (more than digits), 20 in Arabic-Indic digits (only 0-9 count), True (a bool is no age
    although Python counts it as 1), nan, inf, an int and a text of 400 nines (above any float), [30], {"years": 30}.
    years_of is None for each.
[D] "no age": "", "   ", None, the field missing, and something that is no profile at all (None).
[E] refusal_of on stored characters, all in the same world:
      Ada (30) ""; Ben (17) "under 18"; Cleo (no age) "no age".
      A body whose own row states a refused age is refused; any other answers for its leader (the body rows are written
      raw, because the profile writer strips a body's age):
        BodyOfBen, own field 30, leader 17      -> "under 18"
        BodyOfAda, no own age, leader 30        -> ""
        BodyYoung, own field 17, leader 30      -> "under 18"
        BodyBlank, own field "", leader 30      -> ""
        BodyOfCleo, own field 30, leader no age -> "no age"
      Ada saved with 17 -> Ada and BodyOfAda "under 18" at once.
[F] In doubt "profile not readable": an unknown name, "", a row whose JSON is broken, a row whose JSON is a list, a body
    whose leader does not exist, a body whose leader's row is broken, a body whose leader (stored age 30) is itself
    linked (no chains exist, so that is damaged data), a body linked to itself. None of them raises; each of the 8 is
    logged once, with its name, however often it is asked for.
[G] The signatures take the value and nothing else: one parameter each, so no caller can relax the check.
"""
import inspect
import json
import logging
import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory(prefix="variant-age-")
from app.core import paths  # noqa: E402
paths.init(_TMP.name)

from app.core.db import init_schema, transaction  # noqa: E402
init_schema()

from app.core import variant_age as va  # noqa: E402
from app.models.character import save_character_profile  # noqa: E402

FAILED = 0
CHECKS = 0


def check(label, got, want):
    global FAILED, CHECKS
    CHECKS += 1
    ok = got == want and type(got) is type(want)
    FAILED += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f": got {got!r}, want {want!r}"))


def show(value):
    text = ascii(value)
    return text if len(text) < 40 else text[:20] + "..."


UNDER, NOT_PLAIN, NO_AGE, UNREADABLE = (
    "under 18", "age is not a plain number", "no age", "profile not readable")
ARABIC_INDIC_20 = chr(0x662) + chr(0x660)

print("[A] adults")
check("ADULT_YEARS", va.ADULT_YEARS, 18)
for raw, years in ((18, 18.0), (18.0, 18.0), ("18", 18.0), (" 42 ", 42.0), ("18.5", 18.5), (300, 300.0)):
    check(f"years_of({show(raw)})", va.years_of(raw), years)
    check(f"refusal({show(raw)})", va.refusal({"age": raw}), "")

print("[B] under 18")
for raw, years in ((17, 17.0), ("17", 17.0), (17.9, 17.9), ("17.9", 17.9), (0, 0.0), (-20, -20.0),
                   ("17.99999999999999999999", math.nextafter(18.0, 0.0))):
    check(f"years_of({show(raw)})", va.years_of(raw), years)
    check(f"refusal({show(raw)})", va.refusal({"age": raw}), UNDER)

print("[C] not a plain number")
for raw in ("16-17", "18-25", "18+", "ca. 20", "zwanzig", "18,5", "-20", "1e3", ARABIC_INDIC_20, True,
            float("nan"), float("inf"), 10**400 - 1, "9" * 400, [30], {"years": 30}):
    check(f"years_of({show(raw)})", va.years_of(raw), None)
    check(f"refusal({show(raw)})", va.refusal({"age": raw}), NOT_PLAIN)

print("[D] no age")
for raw in ("", "   ", None):
    check(f"years_of({show(raw)})", va.years_of(raw), None)
    check(f"refusal({show(raw)})", va.refusal({"age": raw}), NO_AGE)
check("refusal without the field", va.refusal({}), NO_AGE)
check("refusal of no profile", va.refusal(None), NO_AGE)


def raw_row(name, profile_json):
    with transaction() as conn:
        conn.execute("INSERT INTO characters (name, template, profile_json, config_json, created_at, updated_at) "
                     "VALUES (?, '', ?, '{}', '', '')", (name, profile_json))


print("[E] stored characters and bodies")
for name, fields in (("Ada", {"age": 30}), ("Ben", {"age": 17}), ("Cleo", {})):
    check(f"{name} saved", save_character_profile(name, {"character_name": name, **fields}, create_new=True), True)
raw_row("BodyOfBen", json.dumps({"linked_to": "Ben", "age": 30}))
raw_row("BodyOfAda", json.dumps({"linked_to": "Ada"}))
raw_row("BodyYoung", json.dumps({"linked_to": "Ada", "age": 17}))
raw_row("BodyBlank", json.dumps({"linked_to": "Ada", "age": ""}))
raw_row("BodyOfCleo", json.dumps({"linked_to": "Cleo", "age": 30}))
for name, want in (("Ada", ""), ("Ben", UNDER), ("Cleo", NO_AGE), ("BodyOfBen", UNDER), ("BodyOfAda", ""),
                   ("BodyYoung", UNDER), ("BodyBlank", ""), ("BodyOfCleo", NO_AGE)):
    check(f"refusal_of({name})", va.refusal_of(name), want)
check("Ada saved as 17", save_character_profile("Ada", {"character_name": "Ada", "age": 17}), True)
check("refusal_of(Ada) afterwards", va.refusal_of("Ada"), UNDER)
check("refusal_of(BodyOfAda) afterwards", va.refusal_of("BodyOfAda"), UNDER)

print("[F] in doubt refused")
raw_row("Broken", "{not json")
raw_row("ListRow", "[30]")
raw_row("BodyOfNobody", json.dumps({"linked_to": "Nobody", "age": 30}))
raw_row("BodyOfBroken", json.dumps({"linked_to": "Broken", "age": 30}))
raw_row("Dora", json.dumps({"age": 30}))
raw_row("Middle", json.dumps({"linked_to": "Dora", "age": 30}))
raw_row("BodyOfMiddle", json.dumps({"linked_to": "Middle", "age": 30}))
raw_row("Selfish", json.dumps({"linked_to": "Selfish", "age": 30}))
check("refusal_of(Dora), the sound end of the chain", va.refusal_of("Dora"), "")
DOUBTFUL = ("Nobody", "", "Broken", "ListRow", "BodyOfNobody", "BodyOfBroken", "BodyOfMiddle", "Selfish")


class Heard(logging.Handler):
    """The names in the warnings, instead of the warnings in the output."""
    names = []

    def emit(self, record):
        self.names.append(record.args[0])


va.logger.addHandler(Heard(logging.WARNING))
va.logger.propagate = False
for name in DOUBTFUL * 2:
    check(f"refusal_of({name!r})", va.refusal_of(name), UNREADABLE)
check("one warning for each", Heard.names, list(DOUBTFUL))

print("[G] nothing to relax")
for fn in (va.years_of, va.refusal, va.refusal_of):
    check(f"{fn.__name__} parameters", len(inspect.signature(fn).parameters), 1)

print(f"\n{CHECKS - FAILED}/{CHECKS} checks passed")
sys.exit(1 if FAILED else 0)
