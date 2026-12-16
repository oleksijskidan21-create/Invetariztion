import base64
import json
import os
import re
import httpx

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()

PROMPT_EXTRACT = """Ти — помічник шеф-кухаря та комірника ресторану.
Розпізнай перелік продуктів та їх фактичну кількість із наданого тексту або зображення (рукописний аркуш інвентаризації, накладна чи список).
Поверни ТІЛЬКИ валідний JSON-масив об'єктів без пояснень та markdown:
[{"name": "Назва продукту українською", "qty": 4.2, "unit": "кг"}]
Допустимі одиниці виміру: кг, г, л, мл, шт, уп. Якщо вказано грами (наприклад 500 г), переведи у кг (0.5) або залиш г."""


def _extract_json_array(raw: str) -> list[dict]:
    if not raw:
        return []
    cleaned = re.sub(r"```(?:json)?", "", raw).replace("```", "").strip()
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    try:
        data = json.loads(cleaned)
        return data if isinstance(data, list) else []
    except Exception:
        return []


async def transcribe_voice_groq(audio_bytes: bytes, filename: str = "voice.ogg") -> str:
    if not GROQ_API_KEY:
        return ""
    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}
    files = {"file": (filename, audio_bytes, "audio/ogg")}
    data = {"model": "whisper-large-v3-turbo", "language": "uk"}
    async with httpx.AsyncClient(timeout=45) as client:
        resp = await client.post(url, headers=headers, files=files, data=data)
        if resp.status_code == 200:
            return resp.json().get("text", "").strip()
    return ""


async def parse_items_from_text(text: str) -> list[dict]:
    if not text.strip():
        return []

    # 1. Пробуємо Groq LLM
    if GROQ_API_KEY:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
                    json={
                        "model": "llama-3.3-70b-versatile",
                        "temperature": 0.1,
                        "messages": [
                            {"role": "system", "content": PROMPT_EXTRACT},
                            {"role": "user", "content": text},
                        ],
                    },
                )
                if resp.status_code == 200:
                    content = resp.json()["choices"][0]["message"]["content"]
                    parsed = _extract_json_array(content)
                    if parsed:
                        return parsed
        except Exception:
            pass

    # 2. Фолбек на Gemini
    if GEMINI_API_KEY:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}"
            async with httpx.AsyncClient(timeout=35) as client:
                resp = await client.post(
                    url,
                    json={
                        "contents": [{"parts": [{"text": f"{PROMPT_EXTRACT}\n\nТекст: {text}"}]}],
                    },
                )
                if resp.status_code == 200:
                    content = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                    return _extract_json_array(content)
        except Exception:
            pass

    return []


async def analyze_voice_inventory(audio_bytes: bytes, filename: str = "voice.ogg") -> tuple[str, list[dict]]:
    transcript = await transcribe_voice_groq(audio_bytes, filename)
    if transcript:
        items = await parse_items_from_text(transcript)
        return transcript, items

    # Якщо Groq не налаштований — пробуємо аудіо напряму через Gemini
    if GEMINI_API_KEY:
        try:
            b64 = base64.b64encode(audio_bytes).decode("utf-8")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}"
            async with httpx.AsyncClient(timeout=45) as client:
                resp = await client.post(
                    url,
                    json={
                        "contents": [
                            {
                                "parts": [
                                    {"text": PROMPT_EXTRACT},
                                    {"inline_data": {"mime_type": "audio/ogg", "data": b64}},
                                ]
                            }
                        ]
                    },
                )
                if resp.status_code == 200:
                    content = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                    return "(Голосове повідомлення)", _extract_json_array(content)
        except Exception:
            pass

    return "", []


async def analyze_photo_inventory(image_bytes: bytes, mime_type: str = "image/jpeg") -> list[dict]:
    b64 = base64.b64encode(image_bytes).decode("utf-8")

    # 1. Основний Vision-аналіз через Gemini
    if GEMINI_API_KEY:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}"
            async with httpx.AsyncClient(timeout=45) as client:
                resp = await client.post(
                    url,
                    json={
                        "contents": [
                            {
                                "parts": [
                                    {"text": PROMPT_EXTRACT},
                                    {"inline_data": {"mime_type": mime_type, "data": b64}},
                                ]
                            }
                        ]
                    },
                )
                if resp.status_code == 200:
                    content = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                    parsed = _extract_json_array(content)
                    if parsed:
                        return parsed
        except Exception:
            pass

    # 2. Резервний Vision через Groq
    if GROQ_API_KEY:
        try:
            async with httpx.AsyncClient(timeout=45) as client:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
                    json={
                        "model": "llama-3.2-90b-vision-preview",
                        "temperature": 0.1,
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": PROMPT_EXTRACT},
                                    {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
                                ],
                            }
                        ],
                    },
                )
                if resp.status_code == 200:
                    content = resp.json()["choices"][0]["message"]["content"]
                    return _extract_json_array(content)
        except Exception:
            pass

    return []
