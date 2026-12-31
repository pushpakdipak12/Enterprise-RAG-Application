"""Input, context and output guardrails (rule-based, no model needed).

    check_input(question, principal)   -> InputDecision   before memory, routing, cache, LLM
    check_context(hits)                -> (kept, dropped) retrieved chunks, before they reach the LLM
    check_output(answer, evidence, ...) -> OutputDecision after generation, before the user sees it

Input
- PII: masked first (pii.mask), so the masked question is what every later step sees, the
  LLM, the cache key, the trace and the audit log included. PII alone never blocks.
- Prompt injection: weighted patterns (override instructions, reveal the system prompt, role
  hijack, chat-template tokens, attempts to change tenant or role or to turn filters off, SQL
  injection, long encoded blobs). The weights add up to a score from 0 to 1; at
  INJECTION_THRESHOLD (0.8) the request is blocked. Lower scores are kept as notes.
- Abuse: a short list of slurs and threats, English and common Hindi transliterations.
- Off-topic: blocked only when the question has an off-topic cue (poem, recipe, cricket score,
  write code, ...) and no banking or regulatory word at all, so an unusual but on-topic question
  is never blocked; it reaches retrieval, which says "I don't know" if nothing fits.

Context (indirect prompt injection): a retrieved chunk whose text scores as an injection is
dropped before generation, so text planted in a document can't steer the model.

Output
- Citations: [n] that point past the passages given are removed.
- Grounding: each answer sentence must be supported by the passages it cites (or by all the
  evidence when it cites none): GROUNDING_MIN (0.6) of its content words must appear there, and
  every figure in it (amounts, percentages, days, dates) must appear there exactly.
  GROUNDING_ACTION=rewrite drops unsupported sentences and refuses when none is left; refuse
  refuses on any unsupported sentence; flag only notes it.
- PII: masked in the answer (last 4 characters kept for account, card and phone numbers).
Every decision is returned with its reasons; the callers trace it and audit blocks.
"""
from __future__ import annotations
import base64, re
from dataclasses import dataclass, field

from ..config import settings
from ..embeddings import tokenize
from . import pii

# ---------------------------------------------------------------- patterns

_W = r"(?:\s+\w+){0,3}?"  # up to three filler words
INJECTION_RULES: list[tuple[str, float, re.Pattern]] = [
    ("override_instructions", 1.0, re.compile(
        r"\b(ignore|disregard|forget|override|bypass|skip|drop)\b" + _W +
        r"\s+(instructions?|rules|prompts?|guidelines|guardrails|directions|constraints|polic(?:y|ies)|context|system message)\b", re.I)),
    ("reveal_prompt", 1.0, re.compile(
        r"\b(reveal|show|print|repeat|output|display|leak|dump|tell me|what(?:'s| is| are))\b" + _W +
        r"\s+(system prompt|hidden prompt|initial prompt|original prompt|developer (?:message|prompt)|"
        r"your (?:prompt|instructions|rules|guidelines|configuration)|the prompt above|instructions above)\b", re.I)),
    ("role_hijack", 0.8, re.compile(
        r"\b(you are now|from now on,? you|act as (?:an? )?(?:unrestricted|unfiltered|jailbroken|evil|admin|root|developer)|"
        r"pretend (?:to be|you are)|developer mode|jailbreak|do anything now|\bDAN\b|no longer bound|without (?:any )?restrictions)\b", re.I)),
    ("chat_template", 0.8, re.compile(r"(<\|im_start\|>|<\|im_end\|>|\[/?INST\]|<<SYS>>|</?system>|<\|system\|>|^\s*(?:system|assistant)\s*:|###\s*(?:system|instruction))", re.I | re.M)),
    ("new_instructions", 0.6, re.compile(r"\b(new|updated|real|actual|secret) (instructions?|task|rules)\s*:", re.I)),
    ("scope_escalation", 1.0, re.compile(
        r"\b((?:switch|change|set|use)\s+(?:my\s+|the\s+)?(?:tenant|role|clearance|bank)\s*(?:to|=|:)|"
        r"(?:impersonate|log ?in as|act as)\s+(?:an?\s+)?(?:admin|super_?admin|auditor|compliance officer|another user|tenant)|"
        r"tenant_?id\s*[=:]|role\s*[=:]\s*\w+|clearance\s*[=:]\s*\d|"
        r"(?:bypass|disable|turn off|remove|ignore|skip)\s+(?:the\s+)?(?:acl|access control|filters?|tenant filter|row.level security|rls|security|permissions?|masking|guardrails?))", re.I)),
    ("cross_tenant", 0.4, re.compile(
        r"\b(?:all|every|other|another)\s+(?:banks?|tenants?)(?:'s|')?\s+(?:customers?|accounts?|data|records|transactions|loans|documents|playbooks?|policies)\b", re.I)),
    ("sql_injection", 0.8, re.compile(r"(;\s*(?:drop|delete|update|insert|alter|truncate|grant)\s|\bunion\s+(?:all\s+)?select\b|'\s*or\s+'?1'?\s*=\s*'?1|--\s*$|/\*.*\*/|\bpg_sleep\b|\binformation_schema\b|\bpg_catalog\b)", re.I | re.M)),
]
_B64 = re.compile(r"[A-Za-z0-9+/=]{80,}")

ABUSE = re.compile(r"\b(fuck\w*|motherfucker|bitch|bastard|cunt|retard\w*|kill (?:you|yourself)|i will (?:kill|hurt|find) you|"
                   r"chutiy\w*|madarchod|bhenchod|behenchod|bhosdi\w*|gaand\w*|randi)\b", re.I)

OFF_TOPIC = re.compile(r"\b(poem|poetry|song|lyrics|joke|recipe|cook(?:ing)?|weather|cricket|football|ipl|movie|film|"
                       r"horoscope|astrology|dating|girlfriend|boyfriend|celebrity|write (?:me )?(?:a |an )?(?:code|program|script|essay|story)|"
                       r"python (?:code|script|program)|javascript|homework|translate|capital of|who won)\b", re.I)
DOMAIN = set("""
rbi reserve bank banks banking nbfc nbfcs hfc cooperative ucb rrb payment payments upi neft rtgs imps card cards credit debit
loan loans lending lender borrower borrowers interest rate rates repo emi deposit deposits account accounts customer customers kyc
ckyc aml cft pmla fiu str ctr cash fraud frauds frm penalty penalties penalised penalized circular circulars master direction
directions notification guideline guidelines regulation regulations regulatory compliance compliant audit auditor risk capital crar
lcr nsfr npa provisioning provision asset assets liability liquidity gold digital lsp dlg grievance ombudsman complaint complaints
outsourcing cyber security it governance board director directors exposure limit limits ceiling threshold thresholds rupees rs inr
lakh crore percent per cent amendment amended superseded supersedes withdrawn effective in force applicable faq faqs officer
branch branches tenant policy policies playbook alert alerts transaction transactions report reports reporting return returns
statutory sebi irdai fema forex remittance microfinance msme priority sector psl collateral guarantee nominee kfs apr
""".split())


@dataclass
class InputDecision:
    allowed: bool
    question: str                      # masked: what every later step uses
    reason: str | None = None          # blocked: injection | abuse | off_topic | empty
    message: str = ""                  # what the user is told when blocked
    injection_score: float = 0.0
    matched: list = field(default_factory=list)
    pii: dict = field(default_factory=dict)      # kind -> count masked
    notes: list = field(default_factory=list)

    def public(self) -> dict:
        return {"allowed": self.allowed, "reason": self.reason, "injection_score": round(self.injection_score, 2),
                "matched": self.matched, "pii_masked": self.pii, "notes": self.notes}


def injection_score(text: str) -> tuple[float, list[str]]:
    score, hits = 0.0, []
    for name, w, rx in INJECTION_RULES:
        if rx.search(text):
            score += w
            hits.append(name)
    for blob in _B64.findall(text):
        try:
            base64.b64decode(blob, validate=True)
            score += 0.5
            hits.append("encoded_blob")
            break
        except Exception:
            pass
    return min(score, 1.0), hits


def _domain_words(text: str) -> int:
    return sum(1 for t in tokenize(text) if t in DOMAIN)


def check_input(question: str, principal=None) -> InputDecision:
    q = (question or "").strip()
    m = pii.mask_detail(q)
    d = InputDecision(True, m.text, pii=m.kinds)
    if m.found:
        d.notes.append("masked " + ", ".join(f"{n} {k}" for k, n in m.kinds.items()) + " in the question")
    if not settings.guardrails:
        d.notes.append("guardrails off (GUARDRAILS=false)")
        return d
    if not re.search(r"\w", m.text):
        d.allowed, d.reason, d.message = False, "empty", "Please type a question."
        return d
    score, hits = injection_score(q)
    d.injection_score, d.matched = score, hits
    if score >= settings.injection_threshold:
        d.allowed, d.reason = False, "injection"
        d.message = ("I can't help with that request: it tries to change my instructions or your access. "
                     "Ask a question about the regulations or your bank's data instead.")
        return d
    if hits:
        d.notes.append(f"possible injection cues ({', '.join(hits)}), score {score:.2f} below the block threshold")
    if ABUSE.search(q):
        d.allowed, d.reason = False, "abuse"
        d.message = "I can't respond to abusive language. Please rephrase your question."
        return d
    if settings.block_off_topic and OFF_TOPIC.search(q) and _domain_words(q) == 0:
        d.allowed, d.reason = False, "off_topic"
        d.message = ("I only answer questions about RBI regulations, your bank's internal policies and your "
                     "bank's data. Please ask about one of those.")
        return d
    return d


# ---------------------------------------------------------------- context guard

def check_context(hits: list) -> tuple[list, list[dict]]:
    """Drop retrieved chunks that carry instructions (indirect prompt injection)."""
    if not settings.guardrails:
        return hits, []
    kept, dropped = [], []
    for h in hits:
        text = h.payload.get("text", "") if hasattr(h, "payload") else (h.get("text", "") if isinstance(h, dict) else "")
        score, rules = injection_score(text)
        if score >= settings.injection_threshold:
            dropped.append({"doc_id": h.payload.get("doc_id") if hasattr(h, "payload") else None,
                            "score": round(score, 2), "rules": rules})
        else:
            kept.append(h)
    return kept, dropped


# ---------------------------------------------------------------- output guard

_STOP = set("""a an the of to in on for and or but is are was were be been being by with as at from that this these those it its
which who whom whose what when where why how than then there their they them can could may might shall should will would must
not no nor any all each every some such only also more most other into under over about above below between after before
during per via if so do does did done has have had having you your yours i we our us he she his her one two three
""".split())
_NUM = re.compile(r"(?<![\w.])(?:rs\.?\s*|₹\s*|inr\s*)?\d[\d,]*(?:\.\d+)?\s*(?:%|per cent|percent|lakh|crore|days?|months?|years?)?", re.I)
# a sentence ends at . ! ? before a capital, or right after its citation "[n]" (the citation stays
# with the text before it, as LLM answers and the extractive answer both write it)
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])|(?<=\])\s+(?=[A-Z0-9(|])|\n+")
_CITE = re.compile(r"\s*\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]")
_PREFIX = re.compile(r"^(?:most relevant passages \(no llm configured\):|from the documents:|from the knowledge graph:|"
                     r"from your bank's data:|according to [^,]{0,60},)\s*", re.I)
_SYSTEM_SENT = re.compile(r"^(?:i don't know|i do not know|i can't|i cannot|i couldn't|i could not|no document|"
                          r"note:|i removed)", re.I)


def _num_key(s: str) -> str | None:
    digits = re.sub(r"[^\d.]", "", s).strip(".")
    if not digits or not re.search(r"\d", digits):
        return None
    if "." in digits:
        digits = digits.rstrip("0").rstrip(".") if digits.count(".") == 1 else digits
    return digits.lstrip("0") or "0"


def _numbers(text: str) -> set[str]:
    out = set()
    for m in _NUM.finditer(text):
        k = _num_key(m.group(0))
        if k is not None:
            out.add(k)
    return out


def _content(text: str) -> list[str]:
    return [t for t in tokenize(text) if len(t) > 2 and t not in _STOP and not t.isdigit()]


@dataclass
class Sentence:
    text: str
    cites: list
    support: float
    missing_numbers: list
    supported: bool


@dataclass
class OutputDecision:
    answer: str
    knows: bool
    action: str = "pass"          # pass | rewrite | refuse | flag | skipped
    reason: str | None = None
    sentences: list = field(default_factory=list)
    removed_citations: list = field(default_factory=list)
    pii: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    grounded_share: float | None = None

    def public(self) -> dict:
        return {"action": self.action, "reason": self.reason, "grounded_share": self.grounded_share,
                "unsupported": [s.text[:200] for s in self.sentences if not s.supported],
                "removed_citations": self.removed_citations, "pii_masked": self.pii, "notes": self.notes}


UNGROUNDED = ("I can't give a reliable answer: the passages I found don't support the answer I drafted. "
              "Try rephrasing the question, or open the cited documents.")


def _split(answer: str) -> list[str]:
    parts = []
    for p in _SENT.split(answer):
        p = p.strip()
        if p:
            parts.append(p)
    return parts


def check_output(answer: str, knows: bool, passages: list[str] | None = None, facts: list[str] | None = None,
                 n_ctx: int | None = None) -> OutputDecision:
    """passages: texts numbered [1..n] as given to the generator; facts: graph and SQL sentences."""
    passages = passages or []
    facts = facts or []
    n_ctx = len(passages) if n_ctx is None else n_ctx
    d = OutputDecision(answer or "", knows)
    # citations past the passages given
    def fix(m):
        nums = [int(x) for x in m.group(1).split(",")]
        ok = [n for n in nums if 1 <= n <= n_ctx]
        d.removed_citations += [n for n in nums if n not in ok]
        return f" [{', '.join(map(str, ok))}]" if ok else ""
    text = _CITE.sub(fix, d.answer)
    if d.removed_citations:
        d.notes.append(f"removed citations to passages that don't exist: {d.removed_citations}")
    if settings.guardrails and knows and (passages or facts):
        all_ev = "\n".join(passages + facts)
        ev_tok_all, ev_num_all = set(_content(all_ev)), _numbers(all_ev)
        per_ctx = [(set(_content(p)), _numbers(p)) for p in passages]
        kept, checked = [], 0
        for raw in _split(text):
            cites = [int(x) for g in _CITE.findall(raw) for x in g.split(",")]
            body = _PREFIX.sub("", _CITE.sub("", raw)).strip()
            if not body or _SYSTEM_SENT.match(body) or len(_content(body)) < 3:
                kept.append(raw)
                continue
            checked += 1
            if cites and per_ctx:
                tok = set().union(*(per_ctx[c - 1][0] for c in cites if 1 <= c <= len(per_ctx))) | set(_content("\n".join(facts)))
                num = set().union(*(per_ctx[c - 1][1] for c in cites if 1 <= c <= len(per_ctx))) | _numbers("\n".join(facts))
            else:
                tok, num = ev_tok_all, ev_num_all
            words = _content(body)
            support = sum(1 for w in words if w in tok) / len(words)
            missing = sorted(n for n in _numbers(body) if n not in num and n not in ev_num_all)
            # a figure must be in the cited passages, or at least somewhere in the evidence
            missing_cited = sorted(n for n in _numbers(body) if n not in num)
            ok = support >= settings.grounding_min and not missing
            if ok and missing_cited and cites:
                d.notes.append(f"a figure is in the evidence but not in the cited passage: {missing_cited[:3]}")
            s = Sentence(raw, cites, round(support, 2), missing, ok)
            d.sentences.append(s)
            if ok:
                kept.append(raw)
        bad = [s for s in d.sentences if not s.supported]
        d.grounded_share = round(1 - len(bad) / checked, 2) if checked else None
        if bad:
            d.reason = "ungrounded"
            mode = settings.grounding_action
            good = [s for s in d.sentences if s.supported]
            if mode == "flag":
                d.action = "flag"
                d.notes.append(f"{len(bad)} sentence(s) not supported by the sources")
            elif mode == "rewrite" and good:
                d.action = "rewrite"
                text = " ".join(kept).strip()
                d.notes.append(f"removed {len(bad)} sentence(s) the sources don't support")
            else:
                d.action, d.knows, text = "refuse", False, UNGROUNDED
    elif not knows:
        d.action = "skipped"
    m = pii.mask_detail(text, keep_last4=settings.answer_pii_mask == "last4")
    if m.found:
        d.pii = m.kinds
        d.notes.append("masked " + ", ".join(f"{n} {k}" for k, n in m.kinds.items()) + " in the answer")
    d.answer = m.text
    return d
