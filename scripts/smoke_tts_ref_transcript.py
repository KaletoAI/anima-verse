"""Smoke: stored reference transcripts for voice cloning.

Usage:
    ./.venv/bin/python scripts/smoke_tts_ref_transcript.py

No network, no real Whisper: tts_service._transcribe is replaced by a counter
that returns "Hallo Welt <n>". Works in a temp dir that holds voices/.

Expectations (by hand, from the contract in tts_service):
  (a) voices/X_ref.wav, no sidecar: get_reference_transcript transcribes once
      ("Hallo Welt 1") and writes voices/X_ref.txt; a second call and a call
      with voices/X_ref_norm.wav return the same text, counter stays 1.
  (b) create=False on a voice without sidecar (Y_ref.wav) returns "" and does
      not transcribe (counter still 1), writes nothing.
  (c) set_reference_transcript(X, "") deletes X_ref.txt; set(X, " Neu ") stores
      "Neu".
  (d) resolve_voice_path: rejects "../x.wav", "/etc/passwd",
      "clone:./voices/../secret.wav", "clone:./voices/notes.txt",
      "clone:./voices/missing.wav", ""; accepts "clone:./voices/X_ref.wav".
  (e) generate_ai_hub_tts with a spec whose clone_reference_text_param is
      "reference_text" sends params.reference_text == the stored "Neu" and the
      transcriber is not called (counter unchanged).
  (f) parse_tts_alias_schema with prompt_template
      "female, middle-aged, moderate pitch" and controls.style.param "instruct":
      placeholder == that text, clone_reference_text True; without
      prompt_template the generic placeholder stays.
  (g) list_local_cloned_voices marks X (sidecar) has_transcript True, Y False.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FAILS = []


def check(name, got, want):
    if got == want:
        print(f"OK   {name}")
    else:
        FAILS.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")


tmp = Path(tempfile.mkdtemp(prefix="smoke_tts_ref_"))
os.environ["STORAGE_DIR"] = str(tmp / "storage")
(tmp / "voices").mkdir()
(tmp / "storage").mkdir()
os.chdir(tmp)

from app.core import paths  # noqa: E402
paths.init(str(tmp / "storage"))

from app.core import tts_service as ts  # noqa: E402
from app.core import tts_ai_hub as hub  # noqa: E402

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 28
for name in ("X_ref.wav", "X_ref_norm.wav", "Y_ref.wav"):
    (tmp / "voices" / name).write_bytes(WAV)
(tmp / "voices" / "notes.txt").write_text("x")
(tmp / "secret.wav").write_bytes(WAV)

CALLS = []


def fake_transcribe(path, language):
    CALLS.append((Path(path).name, language))
    return f"Hallo Welt {len(CALLS)}"


ts._transcribe = fake_transcribe

# (a)
x = "./voices/X_ref.wav"
check("a first call transcribes", ts.get_reference_transcript(x, "de"), "Hallo Welt 1")
check("a sidecar written", (tmp / "voices" / "X_ref.txt").read_text(encoding="utf-8").strip(), "Hallo Welt 1")
check("a second call reads", ts.get_reference_transcript(x, "de"), "Hallo Welt 1")
check("a norm copy maps to original", ts.get_reference_transcript("./voices/X_ref_norm.wav", "de"), "Hallo Welt 1")
check("a transcribed once (original file)", CALLS, [("X_ref.wav", "de")])

# (b)
check("b create=False", ts.get_reference_transcript("./voices/Y_ref.wav", create=False), "")
check("b no transcription", len(CALLS), 1)
check("b nothing written", (tmp / "voices" / "Y_ref.txt").exists(), False)

# (c)
check("c empty deletes", (ts.set_reference_transcript(x, ""), (tmp / "voices" / "X_ref.txt").exists()), ("", False))
check("c store edited", ts.set_reference_transcript(x, " Neu "), "Neu")

# (d)
for bad in ("../x.wav", "/etc/passwd", "clone:./voices/../secret.wav",
            "clone:./voices/notes.txt", "clone:./voices/missing.wav", ""):
    try:
        ts.resolve_voice_path(bad)
        check(f"d rejects {bad!r}", "accepted", "ValueError")
    except ValueError:
        check(f"d rejects {bad!r}", "ValueError", "ValueError")
check("d accepts clone value", ts.resolve_voice_path("clone:./voices/X_ref.wav"),
      (tmp / "voices" / "X_ref.wav").resolve())

# (e)
SENT = {}


class _Resp:
    status_code = 200
    headers = {"content-type": "audio/wav"}
    content = WAV + b"\x00" * 64
    text = ""


def fake_post(url, json=None, headers=None, timeout=None):
    SENT.update(json)
    return _Resp()


hub.requests.post = fake_post
spec = hub.TTSAliasSpec(alias="Demo", clone_supported=True, clone_file_slot="reference_audio",
                        clone_reference_text_param="reference_text")
before = len(CALLS)
out = hub.generate_ai_hub_tts("http://hub", "", spec, text="Guten Tag", speaker_wav=x,
                              out_dir=tmp / "storage", transcript_fn=ts.get_reference_transcript)
check("e audio written", bool(out and out.exists()), True)
check("e reference_text sent", SENT.get("params", {}).get("reference_text"), "Neu")
check("e no transcription", len(CALLS), before)

# (f)
schema = {"params": [{"name": "text"}, {"name": "instruct"}, {"name": "reference_text"}],
          "files": [{"name": "reference_audio"}],
          "prompt_template": "female, middle-aged, moderate pitch",
          "tts": {"task": "tts", "text_param": "text", "voice_param": None,
                  "clone": {"supported": True, "file_slot": "reference_audio",
                            "reference_text_param": "reference_text"},
                  "controls": {"style": {"param": "instruct"}}}}
sp = hub.parse_tts_alias_schema("Demo", schema)
check("f placeholder from prompt_template", sp.extra_param_meta()["placeholder"],
      "female, middle-aged, moderate pitch")
check("f capability clone_reference_text", sp.to_capability_dict()["clone_reference_text"], True)
schema2 = json.loads(json.dumps(schema))
del schema2["prompt_template"]
check("f generic placeholder without template",
      hub.parse_tts_alias_schema("Demo", schema2).extra_param_meta()["placeholder"],
      "e.g. calm, warm, slightly raspy")

# (g)
flags = {v["label"]: v["has_transcript"] for v in ts.list_local_cloned_voices()}
check("g has_transcript", (flags.get("X"), flags.get("Y")), (True, False))

print("ALL OK" if not FAILS else f"{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
