"""Smart voice-to-text for the Virtual Office (zero third-party Python dependencies).

Fallback order:
  1. Gemini Flash API (GEMINI_API_KEY or OS keychain) — ~1s, best for mixed Arabic + English
  2. OpenAI Audio API (OPENAI_API_KEY or OS keychain) — ~1s
  3. Local whisper.cpp (`whisper-cli` + ggml model in ~/.mobile-harness/models) — offline
  4. Browser Web Speech API (handled directly in the frontend when no backend engine is set)
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .. import credstore, proc
from ..paths import global_home

GEMINI_SECRET = "voice-gemini-key"
OPENAI_SECRET = "voice-openai-key"
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash")
MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MiB

ALLOWED_MIMES = {
    "audio/webm",
    "audio/ogg",
    "audio/mp4",
    "audio/m4a",
    "audio/x-m4a",
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/x-wav",
}

TRANSCRIBE_PROMPT = (
    "Transcribe this voice message accurately as plain text only. "
    "Output ONLY the spoken words — no commentary, no timestamps, no quotes, no markdown. "
    "Preserve the speaker's exact language, including mixed Arabic and English technical terms."
)


def _secret(env_names: tuple[str, ...], keychain_name: str) -> str:
    for env in env_names:
        if val := os.environ.get(env, "").strip():
            return val
    try:
        return (credstore.get(keychain_name) or "").strip()
    except credstore.StoreError:
        return ""


def _gemini_key() -> str:
    return _secret(("GEMINI_API_KEY", "GOOGLE_API_KEY"), GEMINI_SECRET)


def _openai_key() -> str:
    return _secret(("OPENAI_API_KEY",), OPENAI_SECRET)


def _whisper_setup() -> tuple[str, Path] | None:
    exe = shutil.which("whisper-cli") or shutil.which("whisper-cpp")
    if not exe:
        return None
    dirs = [
        global_home() / "models",
        Path.home() / ".local" / "share" / "whisper",
        Path.home() / ".cache" / "whisper",
        Path("/opt/homebrew/share/whisper-cpp"),
        Path("/usr/local/share/whisper-cpp"),
    ]
    for folder in dirs:
        if not folder.is_dir():
            continue
        models = sorted(folder.glob("ggml-*.bin"), key=lambda p: p.stat().st_size, reverse=True)
        if models:
            return exe, models[0]
    return None


def status() -> dict[str, Any]:
    """Report which voice engines are ready without ever exposing secret values."""
    has_gemini = bool(_gemini_key())
    has_openai = bool(_openai_key())
    has_whisper = _whisper_setup() is not None
    active = (
        "gemini"
        if has_gemini
        else "openai"
        if has_openai
        else "whisper"
        if has_whisper
        else "browser"
    )
    return {
        "active": active,
        "backends": {
            "gemini": has_gemini,
            "openai": has_openai,
            "whisper": has_whisper,
        },
        "keychain": credstore.describe(),
        "modelsDir": str(global_home() / "models"),
    }


def configure(data: dict[str, Any]) -> dict[str, Any]:
    """Save or clear a voice API key in the OS credential store (never plaintext)."""
    provider = str(data.get("provider") or "").strip().lower()
    mapping = {"gemini": GEMINI_SECRET, "openai": OPENAI_SECRET}
    if provider not in mapping:
        raise ValueError("Choose gemini or openai.")
    name = mapping[provider]
    if data.get("clear"):
        credstore.delete(name)
        return {"message": f"Removed {provider} voice key.", **status()}
    key = str(data.get("key") or "").strip()
    if not key or len(key) < 12:
        raise ValueError("Paste a valid API key.")
    credstore.put(name, key)
    return {"message": f"Saved {provider} key in {credstore.describe()}.", **status()}


def _normalize_mime(raw: str) -> str:
    clean = (raw or "audio/webm").split(";", 1)[0].strip().lower()
    if clean == "audio/x-m4a":
        return "audio/mp4"
    if clean == "audio/x-wav":
        return "audio/wav"
    if clean not in ALLOWED_MIMES:
        return "audio/webm"
    return clean


def _transcribe_gemini(audio: bytes, mime: str, key: str) -> str:
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": TRANSCRIBE_PROMPT},
                    {
                        "inlineData": {
                            "mimeType": mime,
                            "data": base64.b64encode(audio).decode("ascii"),
                        }
                    },
                ]
            }
        ],
        "generationConfig": {"temperature": 0.0},
    }
    encoded = json.dumps(payload).encode("utf-8")
    override = os.environ.get("MOBILE_HARNESS_VOICE_MODEL", "").strip()
    models = (override, *GEMINI_MODELS) if override else GEMINI_MODELS
    last_err = ""
    for model in dict.fromkeys(models):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        req = urllib.request.Request(
            url,
            data=encoded,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            candidates = body.get("candidates") or []
            parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            return "".join(str(p.get("text") or "") for p in parts).strip()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
            last_err = f"Gemini API error ({exc.code}): {detail}"
            if exc.code == 404:
                continue
            raise RuntimeError(last_err) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach Gemini API: {exc.reason}") from exc
    raise RuntimeError(last_err or "No Gemini voice model available.")


def _transcribe_openai(audio: bytes, mime: str, key: str) -> str:
    ext = {
        "audio/webm": "webm",
        "audio/ogg": "ogg",
        "audio/mp4": "m4a",
        "audio/mpeg": "mp3",
        "audio/wav": "wav",
    }.get(mime, "webm")
    boundary = f"----mhvoice{uuid.uuid4().hex}"
    chunks = [
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="model"\r\n\r\n'
        f"gpt-4o-mini-transcribe\r\n".encode(),
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="voice.{ext}"\r\n'
        f"Content-Type: {mime}\r\n\r\n".encode(),
        audio,
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    req = urllib.request.Request(
        "https://api.openai.com/v1/audio/transcriptions",
        data=b"".join(chunks),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:200]
        raise RuntimeError(f"OpenAI audio error ({exc.code}): {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach OpenAI API: {exc.reason}") from exc
    return str(body.get("text") or "").strip()


def _transcribe_whisper(audio: bytes, mime: str, exe: str, model: Path) -> str:
    ffmpeg = shutil.which("ffmpeg")
    with tempfile.TemporaryDirectory() as tmp:
        raw_path = Path(tmp) / "input.bin"
        wav_path = Path(tmp) / "input.wav"
        raw_path.write_bytes(audio)
        if mime == "audio/wav":
            wav_path.write_bytes(audio)
        elif ffmpeg:
            conv = proc.run(
                [ffmpeg, "-y", "-i", str(raw_path), "-ar", "16000", "-ac", "1", str(wav_path)],
                timeout=30,
            )
            if not conv.ok:
                raise RuntimeError("ffmpeg could not convert the recorded audio.")
        else:
            raise RuntimeError("Install ffmpeg to convert audio for local whisper-cli.")
        res = proc.run(
            [exe, "-m", str(model), "-f", str(wav_path), "-l", "auto", "-nt", "-np"],
            timeout=60,
        )
        if not res.ok:
            raise RuntimeError(f"whisper-cli failed: {(res.stderr or res.stdout).strip()[:200]}")
        lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        return " ".join(lines).strip()


def transcribe(data: dict[str, Any]) -> dict[str, Any]:
    """Decode base64 audio and transcribe using the first available engine in the fallback chain."""
    encoded = str(data.get("audio") or "").strip()
    if not encoded:
        raise ValueError("No audio recorded.")
    try:
        audio = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise ValueError("Invalid audio encoding.") from exc
    if not 0 < len(audio) <= MAX_AUDIO_BYTES:
        raise ValueError("Recording is empty or over the 10 MB limit.")
    mime = _normalize_mime(str(data.get("mime") or "audio/webm"))

    errors: list[str] = []
    if key := _gemini_key():
        try:
            return {"text": _transcribe_gemini(audio, mime, key), "engine": "gemini"}
        except RuntimeError as exc:
            errors.append(str(exc))
    if key := _openai_key():
        try:
            return {"text": _transcribe_openai(audio, mime, key), "engine": "openai"}
        except RuntimeError as exc:
            errors.append(str(exc))
    if whisper := _whisper_setup():
        try:
            return {"text": _transcribe_whisper(audio, mime, *whisper), "engine": "whisper"}
        except RuntimeError as exc:
            errors.append(str(exc))

    if errors:
        raise RuntimeError(errors[0])
    raise ValueError(
        "Voice transcription is not configured yet. Add a free Gemini API key in Voice settings."
    )
