"""OpenRouter's API (https://openrouter.ai/api/v1), OpenAI's chat format: what blu-cloud asks it.

    chat(key, model, messages, max_tokens, temperature, json_only) -> {"text", "model", "usage"}
    transcribe(key, model, wav_bytes, language) -> {"text", "model"}       (an audio-input model hears a WAV)
    complete(key, body) -> OpenRouter's whole answer (tool calls and all), for Blu's worker (blu/worker/)
    models() -> [{"id", "name", "input": [...], "context", "price_in", "price_out"}]   (public: no key)
    key_info(key) -> {"ok", "label", "limit", "usage"}                       (is the key good?)

The key is passed in by blu-cloud, which reads it from the vault for each call; it is never written anywhere. BASE can be
moved (BLU_OPENROUTER_BASE) for tests, to a stand-in server that speaks the same API.
"""

import base64
import json
import os
import ssl
import urllib.error
import urllib.request

TIMEOUT_S = 120
TITLE = "Blu (OceanBlu)"


class CloudError(Exception):
    pass


def base() -> str:
    return os.environ.get("BLU_OPENROUTER_BASE", "https://openrouter.ai/api/v1").rstrip("/")


def _request(path: str, key: str = "", body: dict | None = None, timeout: float = TIMEOUT_S) -> dict:
    headers = {"Content-Type": "application/json", "X-Title": TITLE, "HTTP-Referer": "https://oceanblu.local/blu"}
    if key:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base() + path, data=data, headers=headers, method="POST" if body else "GET")
    context = ssl.create_default_context() if base().startswith("https") else None
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as reply:
            return json.loads(reply.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as error:
        try:
            said = json.loads(error.read().decode("utf-8", "replace"))
            message = (said.get("error") or {}).get("message") or str(said)[:200]
        except (ValueError, AttributeError):
            message = error.reason
        raise CloudError(f"OpenRouter said {error.code}: {str(message)[:200]}") from None
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        raise CloudError(f"OpenRouter could not be reached: {getattr(error, 'reason', error)}") from None
    except ValueError:
        raise CloudError("OpenRouter's answer was not JSON") from None


def _text(reply: dict) -> str:
    try:
        content = reply["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise CloudError("OpenRouter's answer had no text") from None
    if isinstance(content, list):          # some models answer in parts
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content or "")


def chat(key: str, model: str, messages: list, max_tokens: int = 512, temperature: float = 0.2,
         json_only: bool = False) -> dict:
    if not key:
        raise CloudError("no OpenRouter key: Settings › Blu's brain")
    body = {"model": model, "messages": messages, "max_tokens": int(max_tokens), "temperature": float(temperature)}
    if json_only:
        body["response_format"] = {"type": "json_object"}
    reply = _request("/chat/completions", key, body)
    return {"text": _text(reply), "model": str(reply.get("model") or model), "usage": reply.get("usage") or {}}


# What Blu's worker may send on: OpenAI's chat fields, nothing else (no provider routing, no plugins, no keys).
COMPLETE_FIELDS = ("model", "messages", "tools", "tool_choice", "max_tokens", "max_completion_tokens", "temperature",
                   "top_p", "stop", "response_format", "parallel_tool_calls", "seed", "reasoning")


def complete(key: str, body: dict) -> dict:
    """One chat completion as asked (tools included), answered whole: never streamed."""
    if not key:
        raise CloudError("no OpenRouter key: Settings › Blu's brain")
    clean = {k: body[k] for k in COMPLETE_FIELDS if k in body}
    clean["stream"] = False
    reply = _request("/chat/completions", key, clean, timeout=300)
    if not isinstance(reply.get("choices"), list) or not reply["choices"]:
        raise CloudError("OpenRouter's answer had no choices")
    return reply


LISTEN_PROMPT = {
    "bn": ("Transcribe this meeting audio exactly as spoken. People speak Bangla, often mixed with English: write "
           "Bangla in Bangla script and English words in English. Write only what was said, nothing else. If nobody "
           "speaks, write nothing."),
    "en": ("Transcribe this meeting audio exactly as spoken, in the language spoken (Bangla in Bangla script). Write "
           "only what was said, nothing else. If nobody speaks, write nothing."),
}


def transcribe(key: str, model: str, wav: bytes, language: str = "bn") -> dict:
    """What an audio-input model heard in one piece of a meeting (a WAV, 16 kHz mono)."""
    if not key:
        raise CloudError("no OpenRouter key: Settings › Blu's brain")
    content = [{"type": "text", "text": LISTEN_PROMPT.get(language, LISTEN_PROMPT["en"])},
               {"type": "input_audio", "input_audio": {"data": base64.b64encode(wav).decode(), "format": "wav"}}]
    reply = _request("/chat/completions", key, {"model": model, "messages": [{"role": "user", "content": content}],
                                                 "max_tokens": 1500, "temperature": 0.0})
    return {"text": _text(reply).strip(), "model": str(reply.get("model") or model)}


def models() -> list[dict]:
    reply = _request("/models", timeout=30)
    found = []
    for item in reply.get("data") or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        arch = item.get("architecture") or {}
        pricing = item.get("pricing") or {}
        found.append({"id": str(item["id"])[:120], "name": str(item.get("name") or item["id"])[:120],
                      "input": [str(m) for m in (arch.get("input_modalities") or ["text"])][:6],
                      "context": int(item.get("context_length") or 0),
                      "price_in": str(pricing.get("prompt", ""))[:20], "price_out": str(pricing.get("completion", ""))[:20]})
    return found


def key_info(key: str) -> dict:
    if not key:
        return {"ok": False, "error": "no key"}
    data = _request("/key", key, timeout=30).get("data") or {}
    return {"ok": True, "label": str(data.get("label", ""))[:60], "limit": data.get("limit"), "usage": data.get("usage")}
