"""Speech-to-text transcription: Sarvam Saaras v4 first, then OpenAI-compatible Whisper.

Returns 501 from voice endpoints when neither SARVAM_API_KEY nor STT_API_KEY is configured.
"""

from __future__ import annotations

import logging
from pathlib import Path
import shutil
import subprocess
import tempfile

import httpx

from app.config import (
    get_sarvam_api_key,
    get_stt_api_key,
    get_stt_base_url,
    get_stt_language,
    get_stt_model,
)

logger = logging.getLogger("groundvoice.stt")

SARVAM_STT_URL = "https://api.sarvam.ai/speech-to-text"
SARVAM_STT_MODEL = "saaras:v4"
SARVAM_CHUNK_SECONDS = 25

_MIME_TO_EXT: dict[str, str] = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/opus": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/m4a": ".m4a",
    "audio/x-m4a": ".m4a",
}


class STTUnavailableError(Exception):
    """Raised when no speech-to-text engine key is configured."""


def _clean_mime(mime: str | None) -> str:
    cleaned = (mime or "audio/webm").split(";")[0].strip().lower()
    if not cleaned.startswith("audio/"):
        return "audio/webm"
    return cleaned


def _ext_for_mime(clean_mime: str) -> str:
    return _MIME_TO_EXT.get(clean_mime, ".webm")


def _response_mentions_30s_limit(resp: httpx.Response) -> bool:
    if getattr(resp, "status_code", 200) != 400:
        return False
    body_text = ""
    raw_text = getattr(resp, "text", None)
    if isinstance(raw_text, str):
        body_text = raw_text
    else:
        try:
            body_text = str(resp.json())
        except Exception:
            body_text = ""
    return "30 seconds" in body_text.lower()


def _sarvam_post(
    client: httpx.Client,
    api_key: str,
    audio_bytes: bytes,
    filename: str,
    clean_mime: str,
    language_code: str,
) -> httpx.Response:
    headers = {"api-subscription-key": api_key}
    files = {"file": (filename, audio_bytes, clean_mime)}
    data = {
        "model": SARVAM_STT_MODEL,
        "language_code": language_code,
        "mode": "transcribe",
    }
    return client.post(SARVAM_STT_URL, headers=headers, data=data, files=files)


def _transcribe_sarvam_chunked(
    client: httpx.Client,
    api_key: str,
    audio_bytes: bytes,
    clean_mime: str,
    language_code: str,
) -> str:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise ValueError("Audio longer than 30s requires ffmpeg")

    ext = _ext_for_mime(clean_mime)
    with tempfile.TemporaryDirectory(prefix="gv_stt_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        in_path = tmp_dir / f"in{ext}"
        in_path.write_bytes(audio_bytes)
        out_pattern = str(tmp_dir / "chunk_%03d.wav")

        cmd = [
            ffmpeg_bin,
            "-y",
            "-i",
            str(in_path),
            "-ar",
            "16000",
            "-ac",
            "1",
            "-f",
            "segment",
            "-segment_time",
            str(SARVAM_CHUNK_SECONDS),
            "-reset_timestamps",
            "1",
            out_pattern,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            logger.warning("ffmpeg chunking failed: %s", proc.stderr[-300:])
            raise ValueError("Failed to split audio longer than 30s with ffmpeg.")

        chunks = sorted(tmp_dir.glob("chunk_*.wav"))
        if not chunks:
            raise ValueError("Audio chunking produced no chunks.")

        parts: list[str] = []
        for chunk_path in chunks:
            chunk_bytes = chunk_path.read_bytes()
            if not chunk_bytes:
                continue
            resp = _sarvam_post(
                client=client,
                api_key=api_key,
                audio_bytes=chunk_bytes,
                filename=chunk_path.name,
                clean_mime="audio/wav",
                language_code=language_code,
            )
            resp.raise_for_status()
            body = resp.json()
            piece = str(body.get("transcript") or "").strip()
            if piece:
                parts.append(piece)

    transcript = " ".join(parts).strip()
    if not transcript:
        raise ValueError("Audio transcription returned empty text.")
    return transcript


def _transcribe_sarvam(audio_bytes: bytes, clean_mime: str, api_key: str) -> str:
    language_code = get_stt_language()
    filename = f"note{_ext_for_mime(clean_mime)}"

    with httpx.Client(timeout=60.0) as client:
        resp = _sarvam_post(
            client=client,
            api_key=api_key,
            audio_bytes=audio_bytes,
            filename=filename,
            clean_mime=clean_mime,
            language_code=language_code,
        )
        if _response_mentions_30s_limit(resp):
            return _transcribe_sarvam_chunked(
                client=client,
                api_key=api_key,
                audio_bytes=audio_bytes,
                clean_mime=clean_mime,
                language_code=language_code,
            )
        resp.raise_for_status()
        body = resp.json()

    text = str(body.get("transcript") or "").strip()
    if not text:
        raise ValueError("Audio transcription returned empty text.")
    return text


def _transcribe_whisper(audio_bytes: bytes, clean_mime: str, api_key: str) -> str:
    endpoint = f"{get_stt_base_url()}/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"}
    files = {"file": ("note.webm", audio_bytes, clean_mime)}
    data = {
        "model": get_stt_model(),
        "language": "en",
        "response_format": "json",
    }

    with httpx.Client(timeout=30.0) as client:
        resp = client.post(endpoint, headers=headers, data=data, files=files)
        resp.raise_for_status()
        body = resp.json()

    text = str(body.get("text") or "").strip()
    if not text:
        raise ValueError("Audio transcription returned empty text.")
    return text


def transcribe(audio_bytes: bytes, mime: str = "audio/webm") -> str:
    sarvam_key = get_sarvam_api_key()
    whisper_key = get_stt_api_key()
    if not sarvam_key and not whisper_key:
        raise STTUnavailableError(
            "Speech-to-text requires SARVAM_API_KEY (Sarvam Saaras) or STT_API_KEY "
            "(Groq Whisper or OpenAI Whisper); type a note or configure STT."
        )

    if not audio_bytes:
        raise ValueError("Uploaded audio file is empty.")

    clean_mime = _clean_mime(mime)
    if sarvam_key:
        return _transcribe_sarvam(audio_bytes, clean_mime, sarvam_key)
    return _transcribe_whisper(audio_bytes, clean_mime, whisper_key)
