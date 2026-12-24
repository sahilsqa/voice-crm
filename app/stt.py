"""Speech-to-text transcription via Gemini audio (returns 501 when GEMINI_API_KEY is unset)."""

from __future__ import annotations

import logging

from app.config import get_gemini_api_key, get_gemini_model

logger = logging.getLogger("groundvoice.stt")


class STTUnavailableError(Exception):
    """Raised when no speech-to-text engine key is configured."""


def transcribe(audio_bytes: bytes, mime: str = "audio/webm") -> str:
    api_key = get_gemini_api_key()
    if not api_key:
        raise STTUnavailableError("Speech-to-text requires GEMINI_API_KEY; type a note or configure Gemini.")

    if not audio_bytes:
        raise ValueError("Uploaded audio file is empty.")

    clean_mime = (mime or "audio/webm").split(";")[0].strip().lower()
    if not clean_mime.startswith("audio/"):
        clean_mime = "audio/webm"

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    audio_part = types.Part.from_bytes(data=audio_bytes, mime_type=clean_mime)
    prompt = (
        "Transcribe this Indian-English / Hinglish sales call voice note accurately into clean English text. "
        "Preserve person names, company names, INR currency figures, and day references. "
        "Output ONLY the plain transcript without commentary."
    )
    resp = client.models.generate_content(
        model=get_gemini_model(),
        contents=[prompt, audio_part],
    )
    text = (resp.text or "").strip()
    if not text:
        raise ValueError("Audio transcription returned empty text.")
    return text
