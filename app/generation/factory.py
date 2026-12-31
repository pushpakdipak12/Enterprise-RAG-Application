from __future__ import annotations
from functools import lru_cache

from ..config import settings
from .base import Generator
from .extractive import ExtractiveGenerator


@lru_cache(maxsize=1)
def primary_generator() -> Generator:
    """auto: the model router (Groq, then Gemini) when any key is set, else extractive.
    groq / gemini / llm: the model router, and an error if no key is set. extractive: no LLM."""
    want = settings.gen_backend
    if want != "extractive":
        from ..llm.router import models
        r = models()
        if r:
            from .llm_gen import LLMGenerator
            return LLMGenerator(r)
        if want in ("groq", "gemini", "llm"):
            raise RuntimeError(f"GEN_BACKEND={want} but neither GROQ_API_KEY nor GEMINI_API_KEY is set")
    return ExtractiveGenerator()


@lru_cache(maxsize=1)
def fallback_generator() -> Generator:
    return ExtractiveGenerator()
