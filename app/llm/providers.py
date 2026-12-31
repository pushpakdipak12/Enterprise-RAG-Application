"""Chat providers: Groq (primary) and Google Gemini (backup). Each takes (system, user) and returns
text plus token usage. Timeouts are set on the client (LLM_TIMEOUT_S); retries and breakers are
the router's job, so the SDKs' own retries are turned off."""
from __future__ import annotations
from dataclasses import dataclass, field

from ..config import settings


@dataclass
class ChatOut:
    text: str
    usage: dict = field(default_factory=dict)


class Provider:
    name = "base"
    model = ""
    fast_model = ""

    def chat(self, system: str, user: str, max_tokens: int, json_mode: bool, model: str) -> ChatOut:
        raise NotImplementedError


class GroqProvider(Provider):
    name = "groq"

    def __init__(self, api_key: str, model: str, fast_model: str, timeout_s: float, client=None):
        self.model, self.fast_model = model, fast_model or model
        if client is None:
            from groq import Groq
            client = Groq(api_key=api_key, timeout=timeout_s, max_retries=0)
        self._client = client

    def chat(self, system, user, max_tokens, json_mode, model):
        kw = {"response_format": {"type": "json_object"}} if json_mode else {}
        if settings.groq_reasoning_effort and model.startswith("openai/gpt-oss"):
            # GPT-OSS models think before they answer; "low" spends fewer tokens (Groq's per-minute token
            # limit) and leaves more of max_tokens for the answer itself
            kw["reasoning_effort"] = settings.groq_reasoning_effort
            max_tokens = max_tokens + settings.groq_reasoning_extra_tokens
        resp = self._client.chat.completions.create(
            model=model, temperature=0, max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}], **kw)
        usage = {}
        if getattr(resp, "usage", None):
            usage = {"tokens_in": resp.usage.prompt_tokens, "tokens_out": resp.usage.completion_tokens}
        fr = getattr(resp.choices[0], "finish_reason", None)
        if isinstance(fr, str):
            usage["finish_reason"] = fr
        return ChatOut((resp.choices[0].message.content or "").strip(), usage)


class GeminiProvider(Provider):
    """Google Gemini through the google-genai SDK (pip install google-genai), key GEMINI_API_KEY."""
    name = "gemini"

    def __init__(self, api_key: str, model: str, fast_model: str, timeout_s: float, client=None):
        self.model, self.fast_model = model, fast_model or model
        if client is None:
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout_s * 1000)))
        self._client = client

    def chat(self, system, user, max_tokens, json_mode, model):
        from google.genai import types
        cfg = types.GenerateContentConfig(system_instruction=system, temperature=0, max_output_tokens=max_tokens,
                                          response_mime_type="application/json" if json_mode else None)
        resp = self._client.models.generate_content(model=model, contents=user, config=cfg)
        usage = {}
        um = getattr(resp, "usage_metadata", None)
        if um is not None:
            usage = {"tokens_in": getattr(um, "prompt_token_count", None),
                     "tokens_out": getattr(um, "candidates_token_count", None)}
        return ChatOut((getattr(resp, "text", None) or "").strip(), usage)


def configured() -> list[Provider]:
    """The providers that have a key, in MODEL_ORDER."""
    out = []
    for name in [n.strip().lower() for n in settings.model_order.split(",") if n.strip()]:
        try:
            if name == "groq" and settings.groq_api_key:
                out.append(GroqProvider(settings.groq_api_key, settings.groq_model, settings.groq_fast_model,
                                        settings.llm_timeout_s))
            elif name == "gemini" and settings.gemini_api_key:
                out.append(GeminiProvider(settings.gemini_api_key, settings.gemini_model, settings.gemini_fast_model,
                                          settings.llm_timeout_s))
        except ImportError:
            continue  # SDK not installed: skip that provider
    return out
