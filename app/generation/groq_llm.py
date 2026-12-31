"""Groq chat completion (free tier), key from GROQ_API_KEY."""
from __future__ import annotations
from .base import clean_answer, Generator, GenResult, parse_citations, DONT_KNOW
from .prompt import SYSTEM, user_prompt


class GroqGenerator(Generator):
    name = "groq"

    def __init__(self, api_key: str, model: str, timeout_s: float = 30):
        from groq import Groq
        self.model = model
        self._client = Groq(api_key=api_key, timeout=timeout_s, max_retries=1)

    def generate(self, question: str, hits) -> GenResult:
        resp = self._client.chat.completions.create(
            model=self.model,
            temperature=0,
            max_tokens=600,
            messages=[{"role": "system", "content": SYSTEM},
                      {"role": "user", "content": user_prompt(question, hits)}],
        )
        text = (resp.choices[0].message.content or "").strip()
        usage = {}
        if resp.usage:
            usage = {"tokens_in": resp.usage.prompt_tokens, "tokens_out": resp.usage.completion_tokens}
        if text.lower().startswith("i don't know") or text.lower().startswith("i do not know"):
            return GenResult(DONT_KNOW, [], self.name, self.model, usage, knows=False)
        text = clean_answer(text)
        return GenResult(text, parse_citations(text, len(hits)), self.name, self.model, usage)
