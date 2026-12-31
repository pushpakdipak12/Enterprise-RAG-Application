"""Conversation memory: follow-up questions ("And for longer loans?", "What about for NBFCs?",
"Will that change?") are rewritten into standalone questions from the earlier turns.

Turns are kept per conversation in the LangGraph checkpointer (the thread id is
`<tenant>:<user>:<conversation id>`, built on the server from the verified token, so a user can
only continue their own conversations). Each turn stores the question as asked, the standalone
question it was resolved to, the route, the topic and the reference numbers it used.

Without an LLM key the rewrite is rule-based:
  - a pronoun ("that", "it", "this rule") is replaced by the subject of the previous question
  - "and for X" / "what about (for) X" replaces the previous question's qualifier
    ("up to one year", "for banks") with X, or adds "for X"
  - the previous turn's topic name is added when the follow-up names no topic
With a key, the LLM rewrites it, and the rule rewrite is the fallback.
"""
from __future__ import annotations
import re

from ..tracing import stage
from .llm import agent_llm

_LEAD = re.compile(r"^\s*(?:and|also|ok(?:ay)?|so|then|but)\b[\s,]*", re.I)
_WHAT_ABOUT = re.compile(r"^\s*(?:and\s+)?(?:what|how)\s+about\s+(?:for\s+|in\s+|under\s+)?(.+?)\??\s*$", re.I)
_AND_FOR = re.compile(r"^\s*(?:and|also)\s+(?:for|in|under|with)\s+(.+?)\??\s*$", re.I)
_PRONOUN = re.compile(r"\b(that|it|this|these|those|they|them|the same|this rule|that rule|that limit|this limit|"
                      r"that value|that period|that one)\b", re.I)
_QUALIFIER = re.compile(r"\s+((?:for|of)\s+(?:loans?\s+)?(?:of\s+)?tenor\s+(?:up to|above|below|of)\s+[\w\s-]+?|"
                        r"up to (?:one|1|two|2|three|3) (?:year|years|month|months)|above (?:one|1) years?|"
                        r"for (?:banks|nbfcs?|ucbs?|sfbs?|small finance banks|payments banks|urban co-?operative banks|"
                        r"scheduled commercial banks)|for (?:high|medium|low)-risk customers)\b", re.I)
_SUBJECT = re.compile(r"^\s*(?:as of [^,]+,\s*)?(?:what|which|how long|how many|when)\s+(?:is|are|was|were|does|do)\s+"
                      r"(?:the\s+)?(.+?)\??\s*$", re.I)
_TOPIC_WORDS = re.compile(r"\b(kyc|know your customer|digital lend\w*|loans?|upi|ppi|prepaid|credit cards?|debit cards?|"
                          r"fraud|cyber|outsourc\w*|co-lending|priority sector|nbfcs?|grievance|ombudsman|interest|"
                          r"penal|account aggregator|payment aggregator|credit information|recovery agents?)\b", re.I)


def is_follow_up(question: str, history: list[dict]) -> bool:
    if not history:
        return False
    q = (question or "").strip()
    words = q.split()
    if _WHAT_ABOUT.match(q) or _AND_FOR.match(q):
        return True
    if re.match(r"^\s*(and|also|so|then|but)\b", q, re.I) and len(words) <= 14:
        return True
    if len(words) <= 9 and _PRONOUN.search(q) and not _TOPIC_WORDS.search(q):
        return True
    return False


def subject_of(question: str) -> str:
    m = _SUBJECT.match(question or "")
    s = m.group(1) if m else (question or "").rstrip("?")
    s = re.sub(r"\s+under the .*$|\s+as per .*$", "", s, flags=re.I)
    return s.strip()


def rule_rewrite(question: str, history: list[dict]) -> str:
    prev = history[-1]
    base = prev.get("resolved") or prev.get("question", "")
    q = question.strip()
    m = _WHAT_ABOUT.match(q) or _AND_FOR.match(q)
    if m:
        x = re.sub(r"^for\s+", "", m.group(1).strip().rstrip("?"), flags=re.I)
        from .kg import entity_types_in
        x_is_entity = bool(entity_types_in(x))
        qual = [g for g in _QUALIFIER.finditer(base) if bool(entity_types_in(g.group(1))) == x_is_entity]
        # "longer"/"shorter" against a tenor qualifier means the other tenor band
        if qual and re.search(r"tenor|year", qual[-1].group(1), re.I):
            if re.search(r"\b(longer|above|more than|over)\b", x, re.I):
                x = "loans of tenor above one year"
            elif re.search(r"\b(shorter|up to|less than|below)\b", x, re.I):
                x = "loans of tenor up to one year"
        if qual:
            a, b = qual[-1].span(1)
            out = base[:a] + "for " + x + base[b:]
        else:
            out = base.rstrip("?").rstrip() + " for " + x + "?"
    else:
        q2 = _LEAD.sub("", q)
        subj = subject_of(base)
        out = _PRONOUN.sub("the " + subj if not subj.lower().startswith("the ") else subj, q2, count=1)
        if out == q2:  # nothing to replace: add the context
            out = q2.rstrip("?") + f" ({subj})?"
    topic = prev.get("topic_name")
    if topic and not _TOPIC_WORDS.search(out) and topic.lower() not in out.lower():
        out = out.rstrip("?") + f" under {topic}?"
    out = re.sub(r"\s+", " ", out).strip()
    return out[0].upper() + out[1:] if out else out


REWRITE_SYSTEM = ("Rewrite the user's follow-up question as one standalone question, using the earlier turns "
                  "only to resolve what it refers to. Keep reference numbers and figures exactly. "
                  'Reply as JSON: {"question": "..."}')


def resolve(question: str, history: list[dict]) -> tuple[str, dict]:
    """(standalone question, info for the trace)."""
    with stage("agent.memory", input=question) as s:
        info = {"turns": len(history), "follow_up": False, "method": None}
        if not is_follow_up(question, history):
            s.note(**info)
            return question, info
        info["follow_up"] = True
        llm = agent_llm()
        out = None
        if llm is not None:
            try:
                turns = "\n".join(f"Q: {t.get('resolved') or t['question']}\nA: {t.get('answer', '')[:300]}"
                                  for t in history[-3:])
                out = llm.json(REWRITE_SYSTEM, f"Earlier turns:\n{turns}\n\nFollow-up: {question}", 150)["question"]
                info["method"] = "llm"
            except Exception as e:
                s.status = "fallback"; info["llm_error"] = f"{type(e).__name__}: {e}"[:200]
        if not out:
            out = rule_rewrite(question, history)
            info["method"] = "rules"
        info["resolved"] = out
        info["previous"] = history[-1].get("resolved") or history[-1]["question"]
        s.note(**info)
        s.set_output(out)
        return out, info


def turn_record(question: str, resolved: str, result: dict) -> dict:
    cits = result.get("citations") or []
    return {"question": question, "resolved": resolved, "routes": result.get("plan", {}).get("routes"),
            "answer": (result.get("answer") or "")[:500], "topic": result.get("topic"),
            "topic_name": result.get("topic_name"), "doc_ids": [c.get("doc_id") for c in cits][:6],
            "trace_id": result.get("trace_id")}
