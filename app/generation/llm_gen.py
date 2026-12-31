"""Answer generation through the model router (phase 5): Groq first, Gemini if Groq fails or its
circuit is open. If both fail, AllModelsFailed reaches the caller, which uses the extractive
answer. `backend` in the result is the provider that actually answered."""
from __future__ import annotations
from .base import clean_answer, DONT_KNOW, Generator, GenResult, parse_citations
from .prompt import SYSTEM, user_prompt


class LLMGenerator(Generator):
    name = "llm"

    def __init__(self, router):
        self.router = router
        p = router.primary
        self.model = f"{p.name}:{p.model}" if p else ""

    def generate(self, question: str, hits) -> GenResult:
        out = self.router.chat(SYSTEM, user_prompt(question, hits), 600, purpose="answer")
        text = out.text
        usage = {**out.usage, "fallbacks": [p for p, _ in out.fallbacks]} if out.fallbacks else dict(out.usage)
        if text.lower().startswith(("i don't know", "i do not know")):
            return GenResult(DONT_KNOW, [], out.provider, out.model, usage, knows=False)
        text = clean_answer(text)
        return GenResult(text, parse_citations(text, len(hits)), out.provider, out.model, usage)
