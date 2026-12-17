"""TTS Service - AI-Hub aliases, XTTS v2, F5-TTS, and Magpie backends.

Provides text-to-speech generation with configurable backends:
- AI-Hub: Dynamic TTS aliases discovered at startup (e.g. ZONOS3-Mini, ming-3.0-tts-0.5b)
- XTTS v2: Voice cloning capable, higher quality, slower
- F5-TTS: High-quality voice cloning via Gradio API
- Magpie: Multilingual TTS via REST API (multipart form)
"""
import asyncio
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from app.core import config
from app.core.config_schema import field_default
from app.core.log import get_logger
from app.core.tts_ai_hub import (
    HUB_MODEL_PREFIX,
    TTSAliasSpec,
    discover_ai_hub_tts,
    generate_ai_hub_tts,
)
logger = get_logger("tts")

CLONE_VOICE_PREFIX = "clone:"
_AUDIO_SUFFIXES = (".wav", ".mp3", ".flac", ".ogg", ".opus", ".m4a")


def split_generic_voice(tts_voice: str, legacy_speaker_wav: str = "") -> Tuple[str, str]:
    """Splits a generic ``tts_voice`` value into ``(preset_voice, speaker_wav)``.

    Values starting with ``clone:`` (or pointing directly to an audio file)
    become ``speaker_wav`` for voice-cloning backends; everything else is a
    named preset voice. Falls back to legacy ``tts_speaker_wav`` when
    ``tts_voice`` is empty.
    """
    raw = (tts_voice or "").strip()
    legacy = (legacy_speaker_wav or "").strip()
    if raw.startswith(CLONE_VOICE_PREFIX):
        return "", raw[len(CLONE_VOICE_PREFIX):].strip()
    if raw and (raw.lower().endswith(_AUDIO_SUFFIXES) or "/" in raw or "\\" in raw):
        return "", raw
    if raw:
        return raw, ""
    if legacy:
        return "", legacy
    return "", ""


def list_local_cloned_voices() -> List[Dict[str, str]]:
    """Lists reference audio files in ``./voices`` as generic clone voice entries."""
    voices_dir = Path("./voices")
    out: List[Dict[str, str]] = []
    if not voices_dir.exists():
        return out
    seen_stems = set()
    for f in sorted(voices_dir.iterdir()):
        if not f.is_file() or f.suffix.lower() not in (".wav", ".mp3", ".flac", ".ogg"):
            continue
        stem = f.stem
        # Avoid showing both foo_ref.wav and its cached foo_ref_norm.wav copy
        if stem.endswith("_norm"):
            orig_stem = stem[:-5]
            if orig_stem in seen_stems:
                continue
        seen_stems.add(stem)
        label = stem
        if label.endswith("_norm"):
            label = label[:-5]
        if label.endswith("_ref"):
            label = label[:-4]
        rel = f"./voices/{f.name}"
        out.append({
            "value": f"{CLONE_VOICE_PREFIX}{rel}",
            "path": rel,
            "label": label,
        })
    return out


# ── Reference transcripts ────────────────────────────────────────────────
# Cloning aliases that take the transcript of their reference recording (e.g.
# OmniVoice's reference_text) get it from a sidecar "<stem>.txt" beside the
# ORIGINAL reference file in voices/. It is written once — by the first
# transcription or by an admin edit — and read on every later call; the file is
# the cache. Character TTS settings show and edit it.

_WHISPER_MODEL_NAME = "small"
_WHISPER_CPU_THREADS = 4
_whisper_lock = threading.Lock()
_whisper_model: Any = None
# Recordings whose automatic transcription failed or found no speech, keyed by
# (resolved path, mtime_ns): not retried per TTS call — only after the file
# changed, a restart, or an explicit "Transcribe again".
_failed_transcripts: set = set()
_MAX_TRANSCRIPT_CHARS = 2000


class TranscriberUnavailable(RuntimeError):
    """faster-whisper is not installed (or its model cannot be loaded)."""


def _original_reference(audio_path: Path) -> Path:
    """The original recording of a cached ``<stem>_norm.wav`` copy (when it
    still exists), else the path itself."""
    if audio_path.stem.endswith("_norm"):
        orig_stem = audio_path.stem[:-5]
        try:
            siblings = sorted(audio_path.parent.iterdir())
        except OSError:
            siblings = []
        for f in siblings:
            if f.stem == orig_stem and f.is_file() and f.suffix.lower() in _AUDIO_SUFFIXES:
                return f
    return audio_path


def transcript_path_for(audio_path: Any) -> Path:
    """The sidecar transcript of a reference recording: ``<stem>.txt`` of the
    ORIGINAL file (a ``X_norm.wav`` copy maps to ``X.txt``)."""
    p = Path(audio_path)
    stem = p.stem[:-5] if p.stem.endswith("_norm") else p.stem
    return p.parent / f"{stem}.txt"


def _read_transcript_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _failure_key(audio_path: Path) -> Tuple[str, int]:
    try:
        return str(audio_path.resolve()), audio_path.stat().st_mtime_ns
    except OSError:
        return str(audio_path), 0


def _write_transcript_file(path: Path, text: str) -> None:
    """Atomic write (tmp file + replace); empty text deletes the sidecar."""
    text = (text or "").strip()[:_MAX_TRANSCRIPT_CHARS]
    if not text:
        path.unlink(missing_ok=True)
        return
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(text + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _get_whisper_model() -> Any:
    """The process-wide faster-whisper model (created on first use). Caller holds
    ``_whisper_lock``."""
    global _whisper_model
    if _whisper_model is None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as e:
            raise TranscriberUnavailable("faster-whisper is not installed") from e
        _whisper_model = WhisperModel(_WHISPER_MODEL_NAME, device="cpu", compute_type="int8",
                                      cpu_threads=_WHISPER_CPU_THREADS)
    return _whisper_model


def _transcribe(audio_path: Path) -> str:
    """One faster-whisper run over ``audio_path`` (serialised: one model, bounded
    CPU). The language is detected from the recording itself — the first
    character to use a voice must not decide the language of its transcript.
    Raises TranscriberUnavailable when faster-whisper is missing."""
    with _whisper_lock:
        model = _get_whisper_model()
        segments, _info = model.transcribe(str(audio_path))
        return " ".join(s.text.strip() for s in segments).strip()[:_MAX_TRANSCRIPT_CHARS]


def get_reference_transcript(audio_path: Any, language: str = "", *, create: bool = True) -> str:
    """The stored transcript of a reference recording. With ``create`` and none
    stored yet: transcribe ONCE and store it. Returns "" when there is none (or the
    transcription failed — nothing is written then, and the same file is not tried
    again per call). ``language`` is accepted for the caller signature only; the
    transcription detects the language itself."""
    original = _original_reference(Path(audio_path))
    sidecar = transcript_path_for(original)
    # Writes are atomic, so a plain read needs no lock (and never waits behind a
    # running transcription).
    text = _read_transcript_file(sidecar)
    if text or not create or not original.exists():
        return text
    if _failure_key(original) in _failed_transcripts:
        return ""
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("tts_ref_transcript", str(sidecar.resolve())):
        text = _read_transcript_file(sidecar)
        if text:
            return text
        key = _failure_key(original)
        if key in _failed_transcripts:
            return ""
        try:
            text = _transcribe(original)
        except Exception as e:
            logger.error("Reference transcript for '%s' failed (not retried until the "
                         "file changes or 'Transcribe again'): %s", original, e)
            _failed_transcripts.add(key)
            return ""
        if not text:
            logger.warning("Reference transcript for '%s': no speech recognised", original)
            _failed_transcripts.add(key)
            return ""
        try:
            _write_transcript_file(sidecar, text)
            logger.info("Reference transcript stored: %s", sidecar)
        except OSError as e:
            # The transcript is still usable for this call; nothing else breaks.
            logger.error("Reference transcript for '%s' could not be stored: %s", original, e)
        return text


def set_reference_transcript(audio_path: Any, text: str) -> str:
    """Stores an edited transcript (empty deletes it). Returns the stored text."""
    sidecar = transcript_path_for(_original_reference(Path(audio_path)))
    _write_transcript_file(sidecar, text)
    return _read_transcript_file(sidecar)


def retranscribe_reference(audio_path: Any) -> str:
    """Transcribes again and overwrites the stored transcript (also clears a
    remembered failure). Raises TranscriberUnavailable when faster-whisper is
    missing."""
    original = _original_reference(Path(audio_path))
    sidecar = transcript_path_for(original)
    from app.core.keyed_lock import keyed_lock
    with keyed_lock("tts_ref_transcript", str(sidecar.resolve())):
        _failed_transcripts.discard(_failure_key(original))
        text = _transcribe(original)
        if text:
            _write_transcript_file(sidecar, text)
        return text


def resolve_voice_path(value: str) -> Path:
    """A reference voice named by a client (``clone:./voices/x.wav`` or
    ``./voices/x.wav``) as a path INSIDE ./voices. Raises ValueError for anything
    else (traversal, absolute paths elsewhere, non-audio, missing files)."""
    raw = (value or "").strip()
    if raw.startswith(CLONE_VOICE_PREFIX):
        raw = raw[len(CLONE_VOICE_PREFIX):].strip()
    if not raw:
        raise ValueError("voice is required")
    voices_dir = Path("./voices").resolve()
    p = Path(raw)
    resolved = (p if p.is_absolute() else Path.cwd() / p).resolve()
    if not resolved.is_relative_to(voices_dir) or resolved == voices_dir:
        raise ValueError("voice must be a file in voices/")
    if resolved.suffix.lower() not in _AUDIO_SUFFIXES or not resolved.is_file():
        raise ValueError("voice is not an audio file in voices/")
    return resolved

from app.core.paths import get_storage_dir as _get_storage_dir
_REF_AUDIO_CACHE: Dict[str, str] = {}


# Reference audio specs matching XTTS/F5-TTS expectations
_REF_TARGET_RATE = 24000
_REF_MAX_DURATION = 10  # seconds


def _normalize_reference_audio(audio_path: str) -> str:
    """Normalizes reference audio to 24kHz mono WAV, max 10s.

    Non-WAV files (MP3, FLAC, OGG) or WAV files with wrong sample rate
    are converted on first use. Result is cached in voices/ directory.
    Returns the path to use (original if already OK, normalized otherwise).
    """
    if audio_path in _REF_AUDIO_CACHE:
        return _REF_AUDIO_CACHE[audio_path]

    p = Path(audio_path)
    if not p.exists():
        return audio_path

    needs_convert = False
    reason = ""

    if p.suffix.lower() != ".wav":
        needs_convert = True
        reason = f"non-WAV format ({p.suffix})"
    else:
        # Check WAV properties
        try:
            with open(p, "rb") as wf:
                wf.read(4)  # RIFF
                wf.read(4)  # size
                wf.read(4)  # WAVE
                wf.read(4)  # fmt
                wf.read(4)  # chunk size
                fmt = struct.unpack("<HHIIHH", wf.read(16))
                channels, sample_rate = fmt[1], fmt[2]
                bps = fmt[5]
                file_size = p.stat().st_size
                duration = (file_size - 44) / (sample_rate * channels * bps // 8)
                if sample_rate != _REF_TARGET_RATE:
                    needs_convert = True
                    reason = f"sample rate {sample_rate}Hz"
                elif channels != 1:
                    needs_convert = True
                    reason = f"{channels} channels"
                elif duration > _REF_MAX_DURATION + 2:
                    needs_convert = True
                    reason = f"too long ({duration:.1f}s)"
        except Exception:
            pass

    if not needs_convert:
        _REF_AUDIO_CACHE[audio_path] = audio_path
        return audio_path

    # Build normalized path: same dir, same stem, _norm.wav
    norm_path = p.parent / f"{p.stem}_norm.wav"

    if norm_path.exists():
        logger.debug("Using cached normalized ref: %s", norm_path)
        _REF_AUDIO_CACHE[audio_path] = str(norm_path)
        return str(norm_path)

    # Convert with ffmpeg (preferred) or soundfile (fallback)
    converted = False
    try:
        cmd = [
            "ffmpeg", "-y", "-i", str(p),
            "-ar", str(_REF_TARGET_RATE),
            "-ac", "1",
            "-sample_fmt", "s16",
            "-t", str(_REF_MAX_DURATION),
            str(norm_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode == 0 and norm_path.exists():
            converted = True
        else:
            logger.warning("ffmpeg normalization failed: %s", result.stderr[:200])
    except FileNotFoundError:
        # ffmpeg not installed — try soundfile as fallback
        try:
            import soundfile as sf
            import numpy as np
            data, sr = sf.read(str(p))
            # Stereo to mono
            if len(data.shape) > 1:
                data = np.mean(data, axis=1)
            # Resample to target rate
            if sr != _REF_TARGET_RATE:
                ratio = sr / _REF_TARGET_RATE
                if abs(ratio - round(ratio)) < 0.01 and round(ratio) >= 2:
                    data = data[::int(round(ratio))]
                else:
                    old_len = len(data)
                    new_len = int(old_len * _REF_TARGET_RATE / sr)
                    new_indices = np.linspace(0, old_len - 1, new_len)
                    data = np.interp(new_indices, np.arange(old_len), data)
            # Trim to max duration
            max_samples = _REF_MAX_DURATION * _REF_TARGET_RATE
            if len(data) > max_samples:
                data = data[:max_samples]
            data = data.astype(np.float32)
            peak = np.max(np.abs(data))
            if peak > 1.0:
                data = data / peak
            sf.write(str(norm_path), data, _REF_TARGET_RATE, subtype='PCM_16')
            converted = True
        except ImportError:
            logger.warning("Neither ffmpeg nor soundfile available, using original ref audio (%s): %s",
                          reason, audio_path)
        except Exception as sf_err:
            logger.warning("soundfile normalization failed: %s", sf_err)
    except Exception as e:
        logger.error("Ref audio normalization error: %s", e)

    if converted and norm_path.exists():
        logger.info("Normalized ref audio (%s): %s -> %s", reason, p.name, norm_path.name)
        _REF_AUDIO_CACHE[audio_path] = str(norm_path)
        return str(norm_path)

    _REF_AUDIO_CACHE[audio_path] = audio_path
    return audio_path


def sweep_tts_cache(ttl_hours: Optional[int] = None) -> int:
    """Remove expired TTS audio files from ``tmp/tts_audio``.

    When ``ttl_hours <= 0``, clears the whole directory. Otherwise removes only
    files whose mtime is older than ``ttl_hours`` hours so recently generated
    clips survive restarts and remain replayable.
    """
    out_dir = _get_storage_dir() / "tmp" / "tts_audio"
    if ttl_hours is None:
        try:
            ttl_hours = int(config.get("tts.cache_ttl_hours", field_default("tts", "cache_ttl_hours")))
        except Exception:
            ttl_hours = int(field_default("tts", "cache_ttl_hours"))
    if ttl_hours <= 0:
        if out_dir.exists():
            shutil.rmtree(out_dir)
            logger.info("Temp directory cleared: %s", out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        return 0
    out_dir.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - ttl_hours * 3600
    removed = 0
    for entry in out_dir.iterdir():
        try:
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                entry.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    if removed:
        logger.info("TTS cache sweep: removed %d expired file(s) (>%dh)", removed, ttl_hours)
    return removed


def clear_tts_tmp():
    """Prunes expired temporary TTS audio files at server startup."""
    sweep_tts_cache()


def clean_text_for_tts(text: str) -> str:
    """Cleans LLM response text for TTS output."""
    # Remove options block
    text = re.sub(r'\*\*Option\s+[A-Z]:\*\*\s*\[?[^\]\n]+\]?', '', text)
    # Remove mood marker
    text = re.sub(r'\*\*I\s+feel\s+.+?\*\*', '', text, flags=re.IGNORECASE)
    # Remove markdown bold/italic
    text = re.sub(r'\*{1,3}(.+?)\*{1,3}', r'\1', text)
    # Remove markdown headers
    text = re.sub(r'^#{1,6}\s+', '', text, flags=re.MULTILINE)
    # Markdown links: [text](url) -> text
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    # Remove inline images
    text = re.sub(r'!\[.*?\]\([^)]+\)', '', text)
    # Remove URLs
    text = re.sub(r'https?://\S+', '', text)
    # Remove emojis (common unicode ranges)
    text = re.sub(
        r'[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF\U0001F680-\U0001F6FF'
        r'\U0001F1E0-\U0001F1FF\U00002702-\U000027B0\U0000FE0F]+',
        '', text
    )
    # Collapse multiple blank lines
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def _find_split_pos(buffer: str, i: int) -> int:
    """Finds the split position after a sentence end at index i.

    Includes trailing quotation marks, parentheses and asterisks so they
    do not end up as fragments in the next chunk.
    """
    pos = i + 1
    while pos < len(buffer) and buffer[pos] in '"\'""»›*)':
        pos += 1
    return pos


def split_tts_chunk(buffer: str, min_chars: int) -> tuple:
    """Splits the buffer at the first sentence end after min_chars.

    Detects real sentence ends: period/exclamation/question mark followed by
    a space or newline. Ignores abbreviations (e.g., Dr., Nr.).
    Includes trailing quotation marks/asterisks.

    Args:
        buffer: Accumulated text for TTS.
        min_chars: Minimum number of characters before a sentence end is searched.

    Returns:
        (chunk, rest) — chunk is None if the buffer is too short or has no sentence end.
    """
    if len(buffer) < min_chars:
        return (None, buffer)

    # Search for the first real sentence end FROM min_chars onward
    for i in range(min_chars, len(buffer)):
        ch = buffer[i]

        if ch in '!?':
            pos = _find_split_pos(buffer, i)
            chunk = buffer[:pos].strip()
            remaining = buffer[pos:]
            if chunk:
                return (chunk, remaining)

        elif ch == '.':
            next_idx = i + 1
            # Skip trailing quotation marks
            closing = next_idx
            while closing < len(buffer) and buffer[closing] in '"\'""»›*)':
                closing += 1

            if closing >= len(buffer):
                # Period (+ quotes) at end of text
                chunk = buffer[:closing].strip()
                if chunk:
                    return (chunk, "")
            elif closing < len(buffer) and buffer[closing] in ' \n\t':
                # Period + whitespace — exclude abbreviations
                word_start = i - 1
                while word_start >= 0 and buffer[word_start].isalpha():
                    word_start -= 1
                word_len = i - word_start - 1
                if word_len > 2 or buffer[closing] == '\n':
                    chunk = buffer[:closing].strip()
                    remaining = buffer[closing:]
                    if chunk:
                        return (chunk, remaining)

        elif ch == '\n' and i > 0 and buffer[i - 1] == '\n':
            # Double newline = paragraph end
            chunk = buffer[:i].strip()
            remaining = buffer[i:]
            if chunk:
                return (chunk, remaining)

    # No sentence end after min_chars — search for the LAST sentence end BEFORE it
    for i in range(min(min_chars, len(buffer)) - 1, -1, -1):
        ch = buffer[i]
        if ch in '!?':
            pos = _find_split_pos(buffer, i)
            chunk = buffer[:pos].strip()
            if chunk:
                return (chunk, buffer[pos:])
        elif ch == '.':
            pos = _find_split_pos(buffer, i)
            if pos < len(buffer) and buffer[pos] in ' \n\t':
                word_start = i - 1
                while word_start >= 0 and buffer[word_start].isalpha():
                    word_start -= 1
                word_len = i - word_start - 1
                if word_len > 2 or buffer[pos] == '\n':
                    chunk = buffer[:pos].strip()
                    if chunk:
                        return (chunk, buffer[pos:])

    return (None, buffer)


class TTSService:
    """Manages TTS backends (AI-Hub aliases, XTTS v2, F5-TTS, Magpie) with global + per-character config."""

    def __init__(self):
        self.enabled = False
        self.auto = False
        self.backend = "xtts"
        self.ai_hub_url = ""
        self.ai_hub_api_key = ""
        self.ai_hub_default_alias = ""
        self.ai_hub_extra_aliases: List[str] = []
        self.ai_hub_include_cloud = False
        self.ai_hub_mode = "sync"
        self.ai_hub_timeout = 120
        self._ai_hub_specs: Dict[str, TTSAliasSpec] = {}
        self._ai_hub_reachable = False
        self._ai_hub_discovered = False
        self._ai_hub_lock = threading.Lock()
        self.xtts_url = ""
        self.xtts_speaker_wav = ""
        self.xtts_language = "de"
        self.magpie_url = ""
        self.magpie_voice = ""
        self.magpie_language = "de-DE"
        self.f5_url = ""
        self.f5_ref_audio = ""
        self.f5_ref_text = ""
        self.f5_custom_ckpt = ""
        self.f5_custom_vocab = ""
        self.f5_custom_cfg = ""
        self.f5_remove_silence = False
        self.f5_speed = 1.0
        self.f5_nfe_steps = 32
        self._f5_client = None
        # F5-TTS per-language model registry
        self._f5_language_models: Dict[str, Dict[str, str]] = {}
        self._f5_current_language: Optional[str] = None
        self._f5_model_lock = threading.Lock()
        self._available = None
        self.fallback_backend = ""
        self._load_config()

    def _load_config(self):
        """Loads config from environment variables."""
        self.enabled = os.environ.get("TTS_ENABLED", "false").lower() in ("true", "1", "yes")
        self.auto = os.environ.get("TTS_AUTO", "false").lower() in ("true", "1", "yes")
        self.chunk_size = int(os.environ.get("TTS_CHUNK_SIZE", field_default("tts", "chunk_size")))
        self.backend = os.environ.get("TTS_BACKEND", "xtts").lower()
        self.fallback_backend = os.environ.get("TTS_FALLBACK_BACKEND", "").lower()

        # AI-Hub TTS aliases
        self.ai_hub_url = os.environ.get("TTS_AI_HUB_URL", "").strip().rstrip("/")
        self.ai_hub_api_key = os.environ.get("TTS_AI_HUB_API_KEY", "").strip()
        self.ai_hub_default_alias = os.environ.get("TTS_AI_HUB_DEFAULT_ALIAS", "").strip()
        raw_extra = os.environ.get("TTS_AI_HUB_EXTRA_ALIASES", "")
        self.ai_hub_extra_aliases = [a.strip() for a in raw_extra.split(",") if a.strip()]
        self.ai_hub_include_cloud = os.environ.get("TTS_AI_HUB_INCLUDE_CLOUD", "false").lower() in ("true", "1", "yes")
        self.ai_hub_mode = os.environ.get("TTS_AI_HUB_MODE", "sync").strip().lower() or "sync"
        try:
            self.ai_hub_timeout = max(5, int(os.environ.get("TTS_AI_HUB_TIMEOUT", "120")))
        except ValueError:
            self.ai_hub_timeout = 120
        self._ai_hub_specs = {}
        self._ai_hub_reachable = False
        self._ai_hub_discovered = False

        # XTTS
        self.xtts_url = os.environ.get("TTS_XTTS_URL", "http://localhost:8020").rstrip("/")
        self.xtts_speaker_wav = os.environ.get("TTS_XTTS_SPEAKER_WAV", "")
        self.xtts_language = os.environ.get("TTS_XTTS_LANGUAGE", "de")

        # Magpie
        self.magpie_url = os.environ.get("TTS_MAGPIE_URL", "http://localhost:9000").rstrip("/")
        self.magpie_voice = os.environ.get("TTS_MAGPIE_VOICE", "")
        self.magpie_language = os.environ.get("TTS_MAGPIE_LANGUAGE", "de-DE")

        # F5-TTS
        self.f5_url = os.environ.get("TTS_F5_URL", "http://localhost:7860").rstrip("/")
        self.f5_ref_audio = os.environ.get("TTS_F5_REF_AUDIO", "")
        self.f5_ref_text = os.environ.get("TTS_F5_REF_TEXT", "")
        self.f5_custom_ckpt = os.environ.get("TTS_F5_CUSTOM_CKPT", "")
        self.f5_custom_vocab = os.environ.get("TTS_F5_CUSTOM_VOCAB", "")
        self.f5_custom_cfg = os.environ.get("TTS_F5_CUSTOM_CFG", "")
        self.f5_remove_silence = os.environ.get("TTS_F5_REMOVE_SILENCE", "false").lower() in ("true", "1", "yes")
        self.f5_speed = float(os.environ.get("TTS_F5_SPEED", "1.0"))
        self.f5_nfe_steps = int(os.environ.get("TTS_F5_NFE_STEPS", "32"))
        self._f5_client = None

        # F5-TTS per-language model registry: scan TTS_F5_MODEL_{LANG} env vars
        self._f5_language_models = {}
        prefix = "TTS_F5_MODEL_"
        for key, value in os.environ.items():
            if key.startswith(prefix) and len(key) == len(prefix) + 2:
                lang = key[len(prefix):].lower()
                ckpt = value.strip()
                vocab = os.environ.get(f"TTS_F5_VOCAB_{lang.upper()}", "").strip()
                cfg = os.environ.get(f"TTS_F5_CFG_{lang.upper()}", "").strip()
                self._f5_language_models[lang] = {
                    "ckpt": ckpt,
                    "vocab": vocab,
                    "cfg": cfg or self.f5_custom_cfg,
                }
                logger.info("F5-TTS: language '%s' registered: %s",
                            lang, 'standard' if not ckpt else ckpt.split('/')[-1][:50])

        # Backward compatibility: old TTS_F5_CUSTOM_CKPT as legacy fallback
        if not self._f5_language_models and self.f5_custom_ckpt:
            self._f5_language_models["_legacy"] = {
                "ckpt": self.f5_custom_ckpt,
                "vocab": self.f5_custom_vocab,
                "cfg": self.f5_custom_cfg,
            }
            logger.info("F5-TTS: legacy single-model config (no TTS_F5_MODEL_* variables)")

    def _discover_ai_hub(self, force: bool = False) -> bool:
        """Discovers available AI-Hub TTS aliases + schemas (cached until reload)."""
        if not self.ai_hub_url:
            return False
        with self._ai_hub_lock:
            if self._ai_hub_discovered and not force:
                return self._ai_hub_reachable and bool(self._ai_hub_specs)
            reachable, specs = discover_ai_hub_tts(
                self.ai_hub_url,
                self.ai_hub_api_key,
                default_alias=self.ai_hub_default_alias,
                extra_aliases=self.ai_hub_extra_aliases,
                include_cloud=self.ai_hub_include_cloud,
            )
            self._ai_hub_reachable = reachable
            self._ai_hub_specs = specs
            self._ai_hub_discovered = True
            return reachable and bool(specs)

    def _default_ai_hub_alias(self) -> str:
        """Returns the configured default AI-Hub TTS alias or first discovered local one."""
        if self.ai_hub_default_alias and self.ai_hub_default_alias in self._ai_hub_specs:
            return self.ai_hub_default_alias
        for alias, spec in self._ai_hub_specs.items():
            if spec.local:
                return alias
        if self._ai_hub_specs:
            return next(iter(self._ai_hub_specs))
        return self.ai_hub_default_alias

    def _default_model_id(self) -> str:
        if self.backend == "ai_hub":
            alias = self._default_ai_hub_alias()
            return f"{HUB_MODEL_PREFIX}{alias}" if alias else "ai_hub"
        return self.backend

    def _resolve_target(self, model: str = "") -> Tuple[str, str]:
        """Resolves a generic model identifier into ``(backend, alias)``."""
        raw = (model or "").strip()
        if raw.startswith(HUB_MODEL_PREFIX):
            return "ai_hub", raw[len(HUB_MODEL_PREFIX):].strip()
        if raw == "ai_hub":
            self._discover_ai_hub()
            return "ai_hub", self._default_ai_hub_alias()
        if raw in ("xtts", "magpie", "f5"):
            return raw, ""
        if raw:
            # Bare alias name (e.g. "ZONOS3-Mini")
            self._discover_ai_hub()
            if raw in self._ai_hub_specs:
                return "ai_hub", raw
        if self.backend == "ai_hub":
            self._discover_ai_hub()
            return "ai_hub", self._default_ai_hub_alias()
        return self.backend, ""

    def _check_backend_reachable(self, backend: str) -> bool:
        """Checks whether a given backend is reachable (without loading models)."""
        try:
            if backend == "ai_hub":
                return self._discover_ai_hub(force=True)
            if backend == "xtts":
                resp = requests.get(f"{self.xtts_url}/docs", timeout=5)
                return resp.status_code == 200
            elif backend == "magpie":
                resp = requests.get(self.magpie_url, timeout=5)
                return resp.status_code < 500
            elif backend == "f5":
                resp = requests.get(self.f5_url, timeout=5)
                return resp.status_code == 200
            return False
        except Exception:
            return False

    def is_available(self) -> bool:
        """Checks whether the configured TTS backend is reachable.

        Also discovers AI-Hub TTS aliases at startup whenever an AI-Hub URL is
        configured, so per-character AI-Hub overrides and ``/tts/capabilities``
        are immediately populated.
        """
        if self.ai_hub_url:
            try:
                self._discover_ai_hub(force=True)
            except Exception as e:
                logger.debug("AI-Hub TTS startup discovery failed: %s", e)

        if not self.enabled:
            self._available = False
            return False

        try:
            if self.backend == "ai_hub":
                self._available = self._ai_hub_reachable and bool(self._ai_hub_specs)
            elif self.backend == "xtts":
                resp = requests.get(f"{self.xtts_url}/docs", timeout=5)
                self._available = resp.status_code == 200
            elif self.backend == "magpie":
                resp = requests.get(self.magpie_url, timeout=5)
                self._available = resp.status_code < 500
            elif self.backend == "f5":
                resp = requests.get(self.f5_url, timeout=5)
                self._available = resp.status_code == 200
                if self._available and self._f5_language_models:
                    # Load the first registered language model at startup
                    first_lang = next(iter(self._f5_language_models))
                    if first_lang != "_legacy":
                        self._ensure_f5_model(first_lang)
                    elif self.f5_custom_ckpt:
                        self._ensure_f5_model("")
            else:
                self._available = False
        except requests.exceptions.ConnectionError:
            self._available = False
        except Exception:
            self._available = False

        if not self._available and self.fallback_backend and self.fallback_backend != self.backend:
            logger.warning("Primary backend '%s' not reachable, checking fallback '%s'...",
                          self.backend, self.fallback_backend)
            if self._check_backend_reachable(self.fallback_backend):
                logger.info("Fallback '%s' is available", self.fallback_backend)
                self._available = True
            else:
                logger.warning("Fallback '%s' also not reachable", self.fallback_backend)

        return self._available

    def get_character_config(self, agent_config: Dict[str, Any]) -> Dict[str, Any]:
        """Merges global + per-character TTS settings.

        Per-character values override global defaults. ``tts_voice`` is generic:
        a ``clone:<path>`` entry resolves to ``speaker_wav`` while a preset name
        resolves to ``voice``. Legacy ``tts_speaker_wav`` remains supported as a
        fallback when ``tts_voice`` is empty.
        """
        raw_model = str(agent_config.get("tts_model", "") or "").strip()
        target_backend, _alias = self._resolve_target(raw_model)

        preset_voice, clone_wav = split_generic_voice(
            str(agent_config.get("tts_voice", "") or ""),
            str(agent_config.get("tts_speaker_wav", "") or ""),
        )

        # Global fallback defaults depend on the effective target backend
        if target_backend == "f5":
            default_speaker = self.f5_ref_audio
        elif target_backend == "xtts":
            default_speaker = self.xtts_speaker_wav
        else:
            default_speaker = ""

        if target_backend == "magpie":
            default_voice = self.magpie_voice
            default_language = self.magpie_language
        else:
            default_voice = ""
            default_language = self.xtts_language

        return {
            "enabled": agent_config.get("tts_enabled", self.enabled),
            "auto": agent_config.get("tts_auto", self.auto),
            "model": raw_model,
            "voice": preset_voice or default_voice,
            "speaker_wav": clone_wav or default_speaker,
            "param": str(agent_config.get("tts_param", "") or "").strip(),
            "language": agent_config.get("tts_language", "") or default_language,
        }

    def _generate_ai_hub(
        self,
        alias: str,
        text: str,
        voice: str = "",
        speaker_wav: str = "",
        language: str = "de",
        param: str = "",
    ) -> Optional[Path]:
        """Generates audio via an AI-Hub TTS alias."""
        if not self.ai_hub_url:
            logger.error("AI-Hub TTS error: URL not configured")
            return None
        self._discover_ai_hub()
        eff_alias = alias or self._default_ai_hub_alias()
        spec = self._ai_hub_specs.get(eff_alias)
        if spec is None and eff_alias:
            # On-demand schema fetch for an alias chosen after startup
            _, fetched = discover_ai_hub_tts(
                self.ai_hub_url,
                self.ai_hub_api_key,
                extra_aliases=[eff_alias],
            )
            spec = fetched.get(eff_alias)
            if spec:
                self._ai_hub_specs[eff_alias] = spec
        if spec is None:
            logger.error("AI-Hub TTS error: alias '%s' not available", eff_alias)
            return None

        out_dir = _get_storage_dir() / "tmp" / "tts_audio"
        out_dir.mkdir(parents=True, exist_ok=True)
        return generate_ai_hub_tts(
            self.ai_hub_url,
            self.ai_hub_api_key,
            spec,
            text=text,
            voice=voice,
            speaker_wav=speaker_wav,
            language=language,
            param=param,
            mode=self.ai_hub_mode,
            timeout=self.ai_hub_timeout,
            out_dir=out_dir,
            normalize_fn=_normalize_reference_audio,
            transcript_fn=get_reference_transcript,
        )

    def _generate_with_backend(
        self,
        backend: str,
        text: str,
        voice: str = "",
        speaker_wav: str = "",
        language: str = "",
        alias: str = "",
        param: str = "",
    ) -> Optional[Path]:
        """Generates audio with a specific backend."""
        if backend == "ai_hub":
            return self._generate_ai_hub(
                alias,
                text,
                voice=voice,
                speaker_wav=speaker_wav,
                language=language or self.xtts_language,
                param=param,
            )
        elif backend == "xtts":
            return self._generate_xtts(
                text,
                speaker_wav or self.xtts_speaker_wav,
                language or self.xtts_language)
        elif backend == "magpie":
            return self._generate_magpie(
                text,
                voice or self.magpie_voice,
                language or self.magpie_language)
        elif backend == "f5":
            effective_language = language or self.xtts_language
            speed_override = None
            if param:
                try:
                    speed_override = max(0.1, min(3.0, float(param)))
                except ValueError:
                    pass
            # Thread lock: model switch + generation are atomic
            with self._f5_model_lock:
                if not self._ensure_f5_model(effective_language):
                    logger.warning("F5-TTS: model switch for '%s' failed, "
                                  "trying generation with the current model", effective_language)
                return self._generate_f5(
                    text,
                    speaker_wav or self.f5_ref_audio,
                    self.f5_ref_text,
                    effective_language,
                    speed_override=speed_override)
        else:
            logger.error("Unknown backend: %s", backend)
            return None

    def _cache_ttl_hours(self) -> int:
        try:
            return max(0, int(config.get("tts.cache_ttl_hours", field_default("tts", "cache_ttl_hours"))))
        except Exception:
            return int(field_default("tts", "cache_ttl_hours"))

    @staticmethod
    def _cache_key(
        target_backend: str,
        target_alias: str,
        text: str,
        voice: str,
        speaker_wav: str,
        language: str,
        param: str,
    ) -> str:
        payload = json.dumps(
            [target_backend, target_alias, text.strip(), voice, speaker_wav, language, param],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()[:24]

    @staticmethod
    def _lookup_cache(out_dir: Path, cache_key: str, ttl_hours: int) -> Optional[Path]:
        if ttl_hours <= 0 or not out_dir.is_dir():
            return None
        cutoff = time.time() - ttl_hours * 3600
        prefix = f"cache_{cache_key}."
        for entry in out_dir.iterdir():
            if not entry.name.startswith(prefix) or not entry.is_file():
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if st.st_size <= 0 or st.st_mtime < cutoff:
                continue
            try:
                os.utime(entry, None)
            except OSError:
                pass
            return entry
        return None

    def generate(
        self,
        text: str,
        voice: str = "",
        speaker_wav: str = "",
        language: str = "",
        model: str = "",
        param: str = "",
    ) -> Optional[Path]:
        """Generates an audio file via the resolved backend (character model override or global default).

        Reuses a cached file when ``tts.cache_ttl_hours > 0`` and an identical
        clip is still within its retention window. Tries the primary target
        first. On failure, the fallback backend (TTS_FALLBACK_BACKEND) is used
        if configured.
        """
        if not text.strip():
            return None

        out_dir = _get_storage_dir() / "tmp" / "tts_audio"
        out_dir.mkdir(parents=True, exist_ok=True)

        target_backend, target_alias = self._resolve_target(model)
        ttl_hours = self._cache_ttl_hours()
        cache_key = self._cache_key(
            target_backend, target_alias, text, voice, speaker_wav, language, param
        )
        cached = self._lookup_cache(out_dir, cache_key, ttl_hours)
        if cached is not None:
            logger.debug("TTS cache hit (%s): %s", cache_key[:8], cached.name)
            return cached

        label = f"ai_hub:{target_alias}" if target_backend == "ai_hub" else target_backend
        logger.debug("Text to TTS (%s): %s%s", label, text[:500], '...' if len(text) > 500 else '')

        result = self._generate_with_backend(
            target_backend, text, voice, speaker_wav, language,
            alias=target_alias, param=param,
        )

        if result is None and self.fallback_backend and self.fallback_backend != target_backend:
            logger.warning("Primary backend '%s' failed, trying fallback '%s'...",
                          label, self.fallback_backend)
            fb_alias = self._default_ai_hub_alias() if self.fallback_backend == "ai_hub" else ""
            result = self._generate_with_backend(
                self.fallback_backend, text, voice, speaker_wav, language,
                alias=fb_alias, param=param,
            )
            if result:
                logger.info("Fallback '%s' succeeded", self.fallback_backend)

        if result is not None and result.is_file() and ttl_hours > 0:
            suffix = result.suffix.lower() or ".wav"
            target = out_dir / f"cache_{cache_key}{suffix}"
            if result != target:
                try:
                    os.replace(result, target)
                    return target
                except OSError:
                    return result

        return result

    def _generate_xtts(
        self, text: str, speaker_wav: str, language: str
    ) -> Optional[Path]:
        """XTTS v2: Sends text + speaker reference to xtts-api-server."""
        if not speaker_wav:
            logger.error("XTTS error: speaker_wav is required but not configured. Set TTS_XTTS_SPEAKER_WAV.")
            return None
        speaker_wav = _normalize_reference_audio(speaker_wav)
        try:
            payload = {
                "text": text,
                "language": language,
                "speaker_wav": speaker_wav,
            }

            resp = requests.post(
                f"{self.xtts_url}/tts_to_audio/",
                json=payload,
                timeout=300)
            if resp.status_code == 200:
                filename = f"{uuid.uuid4().hex}.wav"
                out_path = (_get_storage_dir() / "tmp" / "tts_audio") / filename
                out_path.write_bytes(resp.content)
                logger.debug("XTTS: %d bytes -> %s", len(resp.content), out_path)
                return out_path
            else:
                logger.error("XTTS error: HTTP %d - %s", resp.status_code, resp.text[:200])
                return None
        except Exception as e:
            logger.error("XTTS error: %s", e)
            return None

    # Explicit allowlist for Magpie TTS - only these characters pass through.
    # Magpie's character_mapping has no digits or special chars like % @ # etc.
    _MAGPIE_ALLOWED = frozenset(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "äöüÄÖÜß"
        " \t\n"
        ".,!?;:-'\"/()'"
    )

    @staticmethod
    def _clean_text_for_magpie(text: str) -> str:
        """Extra text cleanup for Magpie TTS to avoid pronunciation mapping errors.

        Magpie's phonemizer fails on characters outside its supported set
        (digits, %, @, # etc.). Only characters in _MAGPIE_ALLOWED pass through.
        """
        # Replace common typographic/Unicode characters with allowed equivalents
        replacements = {
            "\u2014": " - ",   # em dash
            "\u2013": " - ",   # en dash
            "\u2026": "...",   # ellipsis
            "\u201e": '"',     # „
            "\u201c": '"',     # "
            "\u201d": '"',     # "
            "\u2018": "'",     # '
            "\u2019": "'",     # '
            "\u00ab": '"',     # «
            "\u00bb": '"',     # »
            "\u2022": ",",     # bullet
            "\u00a0": " ",     # non-breaking space
            "\u200b": "",      # zero-width space
            "\u200d": "",      # zero-width joiner
            "\ufeff": "",      # BOM
            # French/Latin accented characters → ASCII base
            "à": "a", "â": "a", "á": "a", "ã": "a", "å": "a",
            "è": "e", "é": "e", "ê": "e", "ë": "e",
            "ì": "i", "í": "i", "î": "i", "ï": "i",
            "ò": "o", "ó": "o", "ô": "o", "õ": "o",
            "ù": "u", "ú": "u", "û": "u",
            "ý": "y", "ÿ": "y",
            "ç": "c", "ñ": "n",
            "À": "A", "Â": "A", "Á": "A",
            "È": "E", "É": "E", "Ê": "E", "Ë": "E",
            "Î": "I", "Ï": "I",
            "Ô": "O", "Ó": "O",
            "Û": "U", "Ú": "U",
            "Ç": "C", "Ñ": "N",
            # Ampersand → "und"
            "&": " und ",
        }
        for old, new in replacements.items():
            text = text.replace(old, new)

        # Allowlist filter: replace all disallowed characters with spaces
        text = ''.join(c if c in TTSService._MAGPIE_ALLOWED else ' ' for c in text)

        # Collapse multiple spaces/newlines
        text = re.sub(r'[ \t]+', ' ', text)
        text = re.sub(r'\n{2,}', '\n', text)
        return text.strip()

    @staticmethod
    def _transliterate_for_magpie(text: str) -> str:
        """Fallback: replace German umlauts/special chars with ASCII equivalents.

        Magpie's phonemizer sometimes fails on certain umlaut combinations.
        This gives it a second chance with pure ASCII text.
        """
        replacements = {
            "ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss",
            "Ä": "Ae", "Ö": "Oe", "Ü": "Ue",
        }
        for old, new in replacements.items():
            text = text.replace(old, new)
        return text

    def _magpie_sentence_fallback(
        self, text: str, language: str, voice: str) -> Optional[Path]:
        """Synthesize sentence by sentence, concatenating WAV results.

        Splits on sentence-ending punctuation AND newlines (for titles/paragraphs).
        Skips sentences that fail and concatenates the rest.
        Returns None if all sentences fail.
        """
        import wave
        import io

        # Split on sentence-ending punctuation OR newlines
        sentences = re.split(r'(?<=[.!?])\s+|\n+', text)
        sentences = [s.strip() for s in sentences if s.strip()]
        if len(sentences) <= 1:
            return None

        logger.debug("Magpie sentence fallback: %d chunks to process", len(sentences))

        wav_chunks = []
        params_set = False
        wav_params = None

        for i, sentence in enumerate(sentences):
            if not sentence:
                continue
            # Build fresh form_data for each sentence
            sentence_form = {
                "text": (None, sentence),
                "language": (None, language),
                "voice": (None, voice),
            }
            try:
                resp = requests.post(
                    f"{self.magpie_url}/v1/audio/synthesize",
                    files=sentence_form, timeout=60)
                if resp.status_code == 200 and len(resp.content) > 44:
                    bio = io.BytesIO(resp.content)
                    with wave.open(bio, 'rb') as wf:
                        if not params_set:
                            wav_params = wf.getparams()
                            params_set = True
                        wav_chunks.append(wf.readframes(wf.getnframes()))
                else:
                    err_detail = resp.text[:120] if resp.text else "(empty)"
                    logger.warning("Magpie skip [%d/%d] HTTP %d: %s | text: %s...",
                                  i+1, len(sentences), resp.status_code, err_detail, sentence[:50])
            except Exception as e:
                logger.error("Magpie sentence error [%d/%d]: %s", i+1, len(sentences), e)

        if not wav_chunks or not wav_params:
            logger.error("Magpie: all sentences failed")
            return None

        # Concatenate WAV chunks
        filename = f"{uuid.uuid4().hex}.wav"
        out_path = (_get_storage_dir() / "tmp" / "tts_audio") / filename
        with wave.open(str(out_path), 'wb') as out_wf:
            out_wf.setparams(wav_params)
            for chunk in wav_chunks:
                out_wf.writeframes(chunk)

        ok_count = len(wav_chunks)
        total = len(sentences)
        logger.debug("Magpie sentence fallback: %d/%d sentences OK -> %s", ok_count, total, out_path)
        return out_path

    def _generate_magpie(
        self, text: str, voice: str, language: str
    ) -> Optional[Path]:
        """Magpie TTS: Sends text via multipart form to the Magpie REST API."""
        if not voice:
            logger.error("Magpie error: voice is required. Set TTS_MAGPIE_VOICE.")
            return None
        try:
            # Sanitize text for Magpie's phonemizer
            text = self._clean_text_for_magpie(text)
            if not text:
                logger.warning("Magpie: empty text after cleanup, skipping")
                return None

            # Magpie needs locale format "de-DE" (lowercase-UPPERCASE).
            # Extract language from the voice name (Magpie-Multilingual.DE-DE.Name)
            # or map a short form to a locale.
            effective_lang = language
            parts = voice.split(".")
            if len(parts) >= 2:
                raw_lang = parts[1]  # e.g. "DE-DE" from "Magpie-Multilingual.DE-DE.Sofia"
                lang_parts = raw_lang.split("-")
                if len(lang_parts) == 2:
                    effective_lang = f"{lang_parts[0].lower()}-{lang_parts[1].upper()}"
                else:
                    effective_lang = raw_lang.lower()
            elif len(language) == 2:
                effective_lang = f"{language}-{language.upper()}"  # "de" -> "de-DE"
            form_data = {
                "text": (None, text),
                "language": (None, effective_lang),
                "voice": (None, voice),
            }
            resp = requests.post(
                f"{self.magpie_url}/v1/audio/synthesize",
                files=form_data,
                timeout=300)
            if resp.status_code == 200:
                filename = f"{uuid.uuid4().hex}.wav"
                out_path = (_get_storage_dir() / "tmp" / "tts_audio") / filename
                out_path.write_bytes(resp.content)
                logger.debug("Magpie: %d bytes -> %s", len(resp.content), out_path)
                return out_path

            # Mapping error: retry strategies
            if resp.status_code == 400 and "Mapping failed" in resp.text:
                logger.warning("Magpie mapping failed for: %s...", text[:80])

                # Strategy 1: transliterate umlauts
                fallback_text = self._transliterate_for_magpie(text)
                retry_form = {
                    "text": (None, fallback_text),
                    "language": (None, effective_lang),
                    "voice": (None, voice),
                }
                resp2 = requests.post(
                    f"{self.magpie_url}/v1/audio/synthesize",
                    files=retry_form, timeout=300)
                if resp2.status_code == 200:
                    filename = f"{uuid.uuid4().hex}.wav"
                    out_path = (_get_storage_dir() / "tmp" / "tts_audio") / filename
                    out_path.write_bytes(resp2.content)
                    logger.info("Magpie OK after transliteration")
                    return out_path

                err2 = resp2.text[:150] if resp2.text else "(empty)"
                logger.warning("Magpie transliteration also failed: HTTP %d - %s", resp2.status_code, err2)

                # Strategy 2: sentence-by-sentence, skip failures
                logger.warning("Trying sentence-by-sentence fallback")
                return self._magpie_sentence_fallback(
                    fallback_text, effective_lang, voice)

            logger.error("Magpie error: HTTP %d - %s", resp.status_code, resp.text[:200])
            return None
        except Exception as e:
            logger.error("Magpie error: %s", e)
            return None

    def _ensure_f5_model(self, language: str) -> bool:
        """Ensures the correct F5-TTS model for the language is loaded.

        Skips the switch if the language is already active.
        Returns True when the model is ready, False on error.
        """
        lang_key = language.lower() if language else ""

        if lang_key not in self._f5_language_models:
            if "_legacy" in self._f5_language_models:
                lang_key = "_legacy"
            else:
                # No language config and no legacy -> standard F5-TTS_v1
                if self._f5_current_language == "_standard":
                    return True
                return self._switch_to_standard_f5()

        # Already loaded?
        if self._f5_current_language == lang_key:
            return True

        model_info = self._f5_language_models[lang_key]
        ckpt = model_info["ckpt"]

        # Empty ckpt = standard F5-TTS_v1 (no custom model)
        if not ckpt:
            return self._switch_to_standard_f5()

        # Load custom model
        try:
            client = self._get_f5_client()
            logger.info("F5-TTS: loading model for language '%s': %s", lang_key, ckpt.split('/')[-1][:60])
            # Choices: F5-TTS_v1, E2-TTS, Custom
            client.predict(new_choice="Custom", api_name="/switch_tts_model")
            # Base architecture config as default
            cfg = model_info.get("cfg") or self.f5_custom_cfg or (
                '{"dim": 1024, "depth": 22, "heads": 16, "ff_mult": 2, '
                '"text_dim": 512, "text_mask_padding": false, "conv_layers": 4, '
                '"pe_attn_head": 1}'
            )
            client.predict(
                custom_ckpt_path=ckpt,
                custom_vocab_path=model_info.get("vocab", ""),
                custom_model_cfg=cfg,
                api_name="/set_custom_model")
            self._f5_current_language = lang_key
            logger.info("F5-TTS: model for '%s' loaded.", lang_key)
            return True
        except Exception as e:
            logger.error("F5-TTS: model switch for '%s' failed: %s", lang_key, e)
            self._f5_client = None
            self._f5_current_language = None
            return False

    def _switch_to_standard_f5(self) -> bool:
        """Switches to the standard F5-TTS_v1 model (no custom model)."""
        try:
            client = self._get_f5_client()
            logger.info("F5-TTS: switching to standard F5-TTS_v1")
            client.predict(new_choice="F5-TTS_v1", api_name="/switch_tts_model")
            self._f5_current_language = "_standard"
            logger.info("F5-TTS: standard F5-TTS_v1 active.")
            return True
        except Exception as e:
            logger.error("F5-TTS: switch to standard model failed: %s", e)
            self._f5_client = None
            self._f5_current_language = None
            return False

    def _get_f5_client(self):
        """Returns a cached Gradio client for F5-TTS."""
        if self._f5_client is None:
            from gradio_client import Client
            self._f5_client = Client(self.f5_url)
        return self._f5_client

    def _generate_f5(
        self,
        text: str,
        ref_audio: str,
        ref_text: str,
        language: str = "de",
        speed_override: Optional[float] = None,
    ) -> Optional[Path]:
        """F5-TTS: Sends text to the F5-TTS Gradio server via gradio_client."""
        if not ref_audio:
            logger.error("F5-TTS error: ref_audio is required. Set TTS_F5_REF_AUDIO.")
            return None
        ref_audio = _normalize_reference_audio(ref_audio)

        # Auto-transcription when ref_text is empty
        if not ref_text.strip() and Path(ref_audio).exists():
            ref_text = get_reference_transcript(ref_audio, language)
            if not ref_text:
                logger.warning("F5-TTS: ref_text empty, F5-TTS attempts server-side transcription.")

        try:
            from gradio_client import handle_file
            client = self._get_f5_client()
            result = client.predict(
                ref_audio_input=handle_file(ref_audio),
                ref_text_input=ref_text,
                gen_text_input=text,
                remove_silence=self.f5_remove_silence,
                nfe_slider=self.f5_nfe_steps,
                speed_slider=speed_override if speed_override is not None else self.f5_speed,
                api_name="/basic_tts")
            # Result is tuple: (audio_filepath, spectrogram_filepath, ref_text, seed)
            audio_file = result[0] if isinstance(result, (list, tuple)) else result
            if audio_file and Path(audio_file).exists():
                filename = f"{uuid.uuid4().hex}.wav"
                out_path = (_get_storage_dir() / "tmp" / "tts_audio") / filename
                shutil.copy2(audio_file, out_path)
                file_size = out_path.stat().st_size
                logger.debug("F5-TTS: %d bytes -> %s", file_size, out_path)
                return out_path
            else:
                logger.error("F5-TTS error: No audio file in result")
                return None
        except Exception as e:
            # Reset client on error so it reconnects next time
            self._f5_client = None
            logger.error("F5-TTS error: %s", e)
            return None

    def reload(self):
        """Re-reads config from environment."""
        self._load_config()
        self._available = None
        self._f5_client = None
        self._f5_current_language = None

    def _fetch_magpie_voices(self) -> List[Dict[str, str]]:
        voices: List[Dict[str, str]] = []
        if self.magpie_url:
            try:
                resp = requests.get(f"{self.magpie_url}/v1/audio/list_voices", timeout=3)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict):
                        for _lang_group, info in data.items():
                            voice_list = info.get("voices", []) if isinstance(info, dict) else []
                            for v in voice_list:
                                if isinstance(v, str):
                                    voices.append({"value": v, "label": v})
            except Exception:
                pass
        if not voices and self.magpie_voice:
            voices.append({"value": self.magpie_voice, "label": self.magpie_voice})
        return voices

    def capabilities(self) -> Dict[str, Any]:
        """Returns all selectable TTS models (AI-Hub aliases + legacy backends) and cloned voices."""
        if self.ai_hub_url and not self._ai_hub_discovered:
            self._discover_ai_hub()

        models: List[Dict[str, Any]] = []
        # 1. Discovered AI-Hub aliases (local first, then cloud)
        ordered_specs = sorted(
            self._ai_hub_specs.values(),
            key=lambda s: (0 if s.local else 1, s.alias.lower()),
        )
        for spec in ordered_specs:
            models.append(spec.to_capability_dict())

        # 2. Existing legacy backends (XTTS v2, Magpie, F5-TTS)
        models.append({
            "id": "xtts",
            "label": "XTTS v2",
            "source": "legacy",
            "available": self.backend == "xtts" and bool(self._available),
            "voices": [],
            "default_voice": "",
            "supports_clone": True,
            "clone_required": True,
            "extra_param": None,
        })
        models.append({
            "id": "magpie",
            "label": "Magpie (NVIDIA Riva)",
            "source": "legacy",
            "available": self.backend == "magpie" and bool(self._available),
            "voices": self._fetch_magpie_voices() if self.backend == "magpie" or self.magpie_voice else [],
            "default_voice": self.magpie_voice,
            "supports_clone": False,
            "clone_required": False,
            "extra_param": None,
        })
        models.append({
            "id": "f5",
            "label": "F5-TTS",
            "source": "legacy",
            "available": self.backend == "f5" and bool(self._available),
            "voices": [],
            "default_voice": "",
            "supports_clone": True,
            "clone_required": True,
            "extra_param": {
                "kind": "speed",
                "param": "speed",
                "label": "Speaking rate",
                "label_de": "Sprechtempo",
                "default": self.f5_speed,
                "neutral": 1.0,
                "min": 0.1,
                "max": 3.0,
                "placeholder": str(self.f5_speed),
                "placeholder_de": str(self.f5_speed),
                "hint": "Speed multiplier (1.0 = normal, e.g. 0.85 slower, 1.15 faster)",
                "hint_de": "Sprechtempo-Faktor (1.0 = normal, z. B. 0.85 langsamer, 1.15 schneller)",
            },
        })

        return {
            "enabled": self.enabled,
            "default_model": self._default_model_id(),
            "models": models,
            "cloned_voices": list_local_cloned_voices(),
        }

    def status_info(self) -> Dict[str, Any]:
        """Returns status info for availability summary."""
        if self.backend == "ai_hub":
            url = self.ai_hub_url
            default_alias = self._default_ai_hub_alias()
            voice = f"{default_alias} ({len(self._ai_hub_specs)} aliases)" if default_alias else f"{len(self._ai_hub_specs)} aliases"
        elif self.backend == "f5":
            url = self.f5_url
            if self._f5_language_models:
                langs = [k for k in self._f5_language_models if k != "_legacy"]
                if langs:
                    model_name = f"F5-TTS ({','.join(langs)})"
                else:
                    ckpt = self._f5_language_models.get("_legacy", {}).get("ckpt", "")
                    model_name = ckpt.split("/")[-2] if ckpt else "F5-TTS"
            else:
                model_name = "F5-TTS"
            voice = f"ref_audio ({model_name})"
        elif self.backend == "magpie":
            url = self.magpie_url
            voice = self.magpie_voice
        elif self.backend == "xtts":
            url = self.xtts_url
            voice = "speaker_wav"
        else:
            url = ""
            voice = ""
        return {
            "enabled": self.enabled,
            "available": self._available if self._available is not None else False,
            "backend": self.backend,
            "fallback_backend": self.fallback_backend or None,
            "url": url,
            "voice": voice,
            "auto": self.auto,
            "ai_hub_aliases": sorted(self._ai_hub_specs.keys()),
        }


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------
_tts_service: Optional[TTSService] = None


def get_tts_service() -> TTSService:
    """Returns the global TTSService singleton."""
    global _tts_service
    if _tts_service is None:
        _tts_service = TTSService()
    return _tts_service


def initialize_tts_service() -> TTSService:
    """Initializes the TTS service and checks availability. Called at startup."""
    global _tts_service
    _tts_service = TTSService()
    _tts_service.is_available()
    return _tts_service


def reload_tts_service() -> Dict[str, Any]:
    """Reloads the TTS service from .env."""
    global _tts_service
    if _tts_service is None:
        _tts_service = TTSService()
    _tts_service.reload()
    _tts_service.is_available()
    return _tts_service.status_info()


# ---------------------------------------------------------------------------
# Chunked TTS Handler — deduplicated streaming TTS logic
# ---------------------------------------------------------------------------

class ChunkedTTSHandler:
    """Handles chunked TTS generation during SSE streaming.

    Usage in a streaming endpoint::

        handler = ChunkedTTSHandler(agent_config, require_auto=True)
        async for event in agent.stream(...):
            if isinstance(event, ContentEvent):
                for sse in handler.feed(event.content):
                    yield sse
        for sse in await handler.flush():
            yield sse
    """

    def __init__(self, agent_config: Dict[str, Any], *, require_auto: bool = False):
        self.enabled = False
        self._svc = None
        self._cfg: Dict[str, Any] = {}
        self._buffer = ""
        self._tasks: List[Tuple[asyncio.Task, int]] = []
        self._idx = 0
        try:
            svc = get_tts_service()
            if svc.enabled and svc.chunk_size > 0:
                cfg = svc.get_character_config(agent_config)
                if cfg.get("enabled", True) and (not require_auto or cfg.get("auto", False)):
                    self.enabled = True
                    self._svc = svc
                    self._cfg = cfg
        except Exception as e:
            logger.error("TTS Chunk init error: %s", e)

    def _gen_task(self, text: str) -> asyncio.Task:
        return asyncio.create_task(asyncio.to_thread(
            self._svc.generate,
            text=text,
            voice=self._cfg.get("voice", ""),
            speaker_wav=self._cfg.get("speaker_wav", ""),
            language=self._cfg.get("language", "de"),
            model=self._cfg.get("model", ""),
            param=self._cfg.get("param", "")))

    @staticmethod
    def _audio_sse(url: str, index: int, final: bool) -> str:
        return f"data: {json.dumps({'audio_chunk': {'url': url, 'index': index, 'final': final}})}\n\n"

    def feed(self, text: str) -> List[str]:
        """Feed new text, return list of ready SSE audio chunks."""
        if not self.enabled:
            return []
        self._buffer += text
        cleaned = clean_text_for_tts(self._buffer)
        chunk, rest = split_tts_chunk(cleaned, self._svc.chunk_size)
        if chunk and chunk.strip():
            self._buffer = rest
            idx = self._idx
            self._idx += 1
            self._tasks.append((self._gen_task(chunk), idx))

        results = []
        while self._tasks and self._tasks[0][0].done():
            t, i = self._tasks.pop(0)
            try:
                apath = t.result()
                if apath:
                    results.append(self._audio_sse(f"/tts/tmp/{apath.name}", i, False))
            except Exception as e:
                logger.error("TTS Chunk error chunk %d: %s", i, e)
        return results

    async def flush(self) -> List[str]:
        """Flush remaining buffer and await pending tasks. Returns SSE strings."""
        if not self.enabled:
            return []
        remaining = clean_text_for_tts(self._buffer.strip())
        if remaining.strip():
            idx = self._idx
            self._idx += 1
            self._tasks.append((self._gen_task(remaining), idx))
        self._buffer = ""

        results = []
        for t, i in self._tasks:
            try:
                apath = await t
                is_last = (i == self._tasks[-1][1])
                if apath:
                    results.append(self._audio_sse(f"/tts/tmp/{apath.name}", i, is_last))
            except Exception as e:
                logger.error("TTS Chunk error chunk %d: %s", i, e)
        self._tasks = []
        return results
