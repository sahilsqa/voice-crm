"""Text-to-speech synthesis via Sarvam Bulbul v4 Flash REST API."""

from __future__ import annotations

import base64
import logging
import re

import httpx

from app.config import (
    get_sarvam_api_key,
    get_tts_language,
    get_tts_model,
    get_tts_speaker,
)

logger = logging.getLogger("groundvoice.tts")

SARVAM_TTS_URL = "https://api.sarvam.ai/text-to-speech"
MAX_TTS_CHARS = 1500


class TTSUnavailableError(Exception):
    """Raised when no text-to-speech engine key is configured."""


def _clean_text(text: str) -> str:
    """Strip markdown asterisks/backticks and trim to MAX_TTS_CHARS."""
    cleaned = re.sub(r"[*`]+", "", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:MAX_TTS_CHARS].strip()


def synthesize(text: str, language: str | None = None) -> bytes:
    """Synthesize text into MP3 bytes using Sarvam Bulbul TTS."""
    api_key = get_sarvam_api_key()
    if not api_key:
        raise TTSUnavailableError(
            "Text-to-speech requires SARVAM_API_KEY (Sarvam Bulbul)."
        )

    cleaned = _clean_text(text)
    if not cleaned:
        raise ValueError("Text for speech synthesis cannot be empty.")

    payload = {
        "text": cleaned,
        "language_code": (language or "").strip() or get_tts_language(),
        "model": get_tts_model(),
        "speaker": get_tts_speaker(),
        "output_audio_codec": "mp3",
    }
    headers = {"api-subscription-key": api_key}

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(SARVAM_TTS_URL, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()

    audios = body.get("audios") or []
    if not audios or not isinstance(audios[0], str) or not audios[0].strip():
        raise ValueError("Text-to-speech response contained no audio.")

    return base64.b64decode(audios[0])
