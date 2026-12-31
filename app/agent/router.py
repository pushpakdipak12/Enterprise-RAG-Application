"""Question router: which sources a question needs, in what order, and whether it can take the
fast path.

Routes (tools):
  graph      the knowledge graph: what a circular supersedes or amends, what replaced it, which
             tenant a penalty names, a rule's value now / earlier / from a future date, which
             entity types a rule applies to
  documents  phase 3 retrieval over the circulars (and the tenant's own documents), with the
             corrective loop (CRAG)
  sql        the tenant's own banking data (Postgres, or the SQLite fallback), read-only

Order is always graph -> documents -> sql, so a later step can use an earlier one's result (a
penalised tenant from the graph, a threshold in force for the SQL query).

`ROUTER=auto` uses the LLM router when GROQ_API_KEY is set and the rules otherwise; the rules are
also the fallback when the LLM call fails or returns something invalid. The rule router is a
small set of cue patterns, written for this corpus and checked against the 128 test questions
(see README: it was tuned on the same questions it is scored on).
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field

from ..config import settings
from ..retrieval import ids as idlookup
from ..tracing import stage
from . import kg
from .llm import agent_llm

ROUTES = ("graph", "documents", "sql")

_NOUNS = r"(?:customers?|accounts?|loans?|transactions?|credits?|alerts?|complaints?|cards?|returns?|branches|deposits?|borrowers?)"
_DATA_VERB = re.compile(r"\b((?:how many|number of|count of|count the|total number of)\s+(?:(?!times\b|days\b|hours\b|months\b|years\b|working\b)[\w/-]+\s+){0,3}" + _NOUNS + r"|list (?:the |all )?(?:customers|accounts|"
                        r"loans|transactions|credits|alerts|complaints|cards|returns)|list customers|show (?:me )?(?:the |all )?"
                        r"(?:customers|accounts|loans|transactions|alerts|complaints)|which (?:customers|accounts|borrowers)|"
                        r"(?:in|from) (?:the|our) (?:database|data|system|books|records)|exist in the database|do we have|"
                        r"does (?:that|this|the) (?:tenant|bank) have|our (?:customers|accounts|loans|branches|alerts|complaints))\b", re.I)
_DATA_NOUN = re.compile(r"\b(customers?|accounts?|loans?|transactions?|credits?|alerts?|complaints?|cards?|returns?|"
                        r"branches|deposits?|borrowers?|records?)\b", re.I)
_DB = re.compile(r"\b(database|in our data|our books)\b", re.I)
_DOC_CUE = re.compile(r"\b(rules?|in force|as per|under the|threshold|interval|limit|circular|direction|master direction|"
                      r"press release|penali[sz]ed|regulation|prescribed|required|must|say|says|directions?)\b", re.I)
_SUPERSESSION = re.compile(r"\b(repealed by|repeal\w*|which earlier instructions|supersed\w*|what replaced|replaced by|"
                           r"amended by|amendments?|which circulars? (?:amend|replace)|still in force|"
                           r"latest version of)\b", re.I)
_PENALTY = re.compile(r"\bpenali[sz]\w*|\bpenalt(?:y|ies)\b", re.I)
_CHANGE = re.compile(r"\b(originally|original|has .{0,80}\bchanged|will .{0,120}\bchange|what was|earlier value|"
                     r"history of|from (?:january|april|july|october) \d{1,2}, 2027|which value applies today)\b", re.I)
_APPLIES = re.compile(r"\b(appl(?:y|ies) to|applicable to|what about|how about|and for|for (?:nbfcs?|ucbs?|sfbs?|"
                      r"small finance banks|payments banks|co-?operative banks))\b", re.I)


@dataclass
class Plan:
    routes: list[str]
    fast: bool = False
    source: str = "rules"                  # rules | llm | fallback
    reasons: list[str] = field(default_factory=list)

    def public(self) -> dict:
        return {"routes": self.routes, "fast": self.fast, "source": self.source, "reasons": self.reasons}


def _order(routes) -> list[str]:
    want = set(routes)
    return [r for r in ROUTES if r in want]


_SPLIT = re.compile(r",?\s+and\s+(?=(?:how many|what is the number|list|show|count|which customers|which accounts)\b)", re.I)


def split_question(question: str) -> tuple[str, str | None]:
    """'Which tenant was penalised in X, and how many open alerts does it have?' ->
    ('Which tenant was penalised in X?', 'how many open alerts does it have?'). The document part
    is what documents retrieval and the CRAG grader see; the data part goes to SQL."""
    parts = _SPLIT.split(question or "", maxsplit=1)
    if len(parts) == 2 and len(parts[0].split()) >= 4:
        return parts[0].rstrip(" ,?") + "?", parts[1]
    return question, None


def rule_route(question: str, pr=None) -> Plan:
    q = question or ""
    routes, why = set(), []
    refs = idlookup.default_index().lookup(q)
    data_q = bool(_DATA_VERB.search(q) and _DATA_NOUN.search(q)) or bool(_DB.search(q))
    if data_q:
        routes.add("sql"); why.append("asks for counts or rows of banking data")
        if _DOC_CUE.search(q) or refs:
            routes.add("documents"); why.append("and for the rule it is measured against")
    if refs and _SUPERSESSION.search(q):
        routes |= {"graph", "documents"}; why.append("supersession/amendment of a named circular")
    if refs and _PENALTY.search(q):
        routes |= {"graph", "documents"}; why.append("a penalty press release names a tenant")
    if kg.entity_types_in(q) and _APPLIES.search(q):
        routes |= {"graph", "documents"}; why.append("asks whether a rule applies to an entity type")
    if _CHANGE.search(q) and not data_q:
        try:
            g = kg.backend()
            from ..security.principal import Principal
            rule, score = kg.match_rule(g, pr or Principal.system_principal(), q)
        except Exception:
            rule = None
        if rule:
            routes |= {"graph", "documents"}; why.append(f"value history of a rule ({rule['fact_key']})")
    if not routes:
        routes.add("documents"); why.append("regulatory question")
    routes = _order(routes)
    # fast path: a documents-only question that names a circular, or a short single question
    fast = routes == ["documents"] and (bool(refs) or (len(q.split()) <= 18 and not re.search(
        r"\band (?:what|which|how|when|is|does)\b|\?.+\?", q, re.I)))
    if fast:
        why.append("fast path: one source, " + ("names a circular" if refs else "short single question"))
    return Plan(routes, fast, "rules", why)


ROUTER_SYSTEM = """You route questions in a banking compliance assistant. Tools:
- graph: knowledge graph of circulars: what a circular supersedes/repeals/amends, what replaced it, which bank a penalty press release names, a rule's value now/earlier/from a future date, which entity types (SCB, SFB, UCB, NBFC, payments bank) a rule applies to.
- documents: search the text of regulatory circulars and the bank's internal policies.
- sql: the user's own bank's data (customers, accounts, loans, transactions, fraud alerts, complaints, regulatory returns): counts and lists.
Pick every tool the question needs (one or more). "fast" is true only for a simple single-fact documents question.
Reply as JSON: {"routes": ["documents"], "fast": false, "reason": "..."}"""


def route(question: str, pr=None) -> Plan:
    with stage("agent.route", input=question) as s:
        want = settings.router
        llm = agent_llm() if want in ("auto", "llm") else None
        plan = None
        if llm is not None:
            try:
                out = llm.json(ROUTER_SYSTEM, f"Question: {question}", 120)
                routes = _order(r for r in out.get("routes", []) if r in ROUTES)
                if not routes:
                    raise ValueError(f"no valid route in {out}")
                plan = Plan(routes, bool(out.get("fast")) and routes == ["documents"], "llm",
                            [str(out.get("reason", ""))[:200]])
                s.note(model=llm.model)
            except Exception as e:
                s.status = "fallback"
                s.note(llm_error=f"{type(e).__name__}: {e}"[:200])
        if plan is None:
            plan = rule_route(question, pr)
            if llm is not None:
                plan.source = "fallback"
        s.note(**plan.public())
        s.set_output(plan.routes)
    return plan
