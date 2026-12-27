"""Speech-to-text transcription via OpenAI-compatible /audio/transcriptions (Groq/OpenAI Whisper).

Returns 501 from /api/voice when STT_API_KEY is unset.
"""

from __future__ import annotations

import logging

import httpx

from app.config import get_stt_api_key, get_stt_base_url, get_stt_model

logger = logging.getLogger("groundvoice.stt")


class STTUnavailableError(Exception):
    """Raised when no speech-to-text engine key is configured."""


def transcribe(audio_bytes: bytes, mime: str = "audio/webm") -> str:
    api_key = get_stt_api_key()
    if not api_key:
        raise STTUnavailableError(
            "Speech-to-text requires STT_API_KEY (Groq Whisper or OpenAI Whisper); type a note or configure STT."
        )

    if not audio_bytes:
        raise ValueError("Uploaded audio file is empty.")

    clean_mime = (mime or "audio/webm").split(";")[0].strip().lower()
    if not clean_mime.startswith("audio/"):
        clean_mime = "audio/webm"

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
