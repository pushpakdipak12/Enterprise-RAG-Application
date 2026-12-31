"""Phase 4 knowledge graph of the corpus: circulars, what they supersede and amend, their topics,
the rules and thresholds they set, and the entity types the rules apply to.

    (:Circular)-[:SUPERSEDES]->(:Circular)       catalog `supersedes` (the repeal lists)
    (:Circular)-[:AMENDS]->(:Circular)           catalog `amends`
    (:Circular)-[:MENTIONS]->(:Circular)         reference numbers found in the text (id_index.json)
    (:Circular)-[:ABOUT]->(:Topic)
    (:Circular)-[:SETS {value, stage, paragraph, effective_date, status}]->(:Rule)
    (:Circular)-[:APPLIES_TO]->(:EntityType)     SCB, SFB, UCB, NBFC, PB
    (:Rule)-[:APPLIES_TO]->(:EntityType)         from the setting circular
    (:Circular)-[:PENALISES]->(:Tenant)          monetary-penalty press releases
    (:Rule {tenant_id})                          a tenant's internal thresholds (private, like its documents)

Every Circular node carries the same access fields as its chunks in Qdrant (tenant_id,
topic, min_clearance, acl_roles, is_latest) and every query filters on them inside the query,
for both backends: Neo4j (Cypher, `NEO4J_URI`) and the in-memory graph (no server). A rule's
value is only returned if the principal may read the circular that set it, so a tenant's
internal threshold or a restricted fraud rule never reaches a user who can't read its document.

The builder writes data/kg.json (nodes + edges); `scripts/build_graph.py` loads it into Neo4j.
"""
from __future__ import annotations
import csv, json, re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

from ..config import settings, APP_DIR
from ..security.policy import can_read
from ..security.principal import Principal
from ..tracing import stage

ENTITY_TYPES = {
    "SCB": "scheduled commercial bank", "SFB": "small finance bank", "UCB": "urban co-operative bank",
    "NBFC": "non-banking financial company", "PB": "payments bank",
}
ENTITY_PLURAL = {"SCB": "Scheduled commercial banks", "SFB": "Small finance banks", "UCB": "Urban co-operative banks",
                 "NBFC": "Non-banking financial companies", "PB": "Payments banks"}
# words in a question -> entity type code
ENTITY_WORDS = [
    (re.compile(r"\bnbfcs?\b|non-?banking financial compan(?:y|ies)", re.I), "NBFC"),
    (re.compile(r"\bsmall finance banks?\b|\bsfbs?\b", re.I), "SFB"),
    (re.compile(r"\burban co-?operative banks?\b|\bucbs?\b|\bco-?operative banks?\b", re.I), "UCB"),
    (re.compile(r"\bpayments? banks?\b", re.I), "PB"),
    (re.compile(r"\b(?:scheduled )?commercial banks?\b|\bscbs?\b", re.I), "SCB"),
]
_STOP = set("""a an the of for to in on at by with from and or is are was were be been what which who whom
how many much does do did has have had it its this that these those as per under into than then when
within after before up any all each there their our my your us we i rbi reserve bank""".split())


def _toks(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", (text or "").lower()) if t not in _STOP}


def entity_types_in(text: str) -> list[str]:
    out = []
    for rx, code in ENTITY_WORDS:
        if rx.search(text or "") and code not in out:
            out.append(code)
    return out


# ---------------------------------------------------------------- building the graph

def _tenant_values():
    """The per-tenant internal values the synthetic internal documents were generated from."""
    path = APP_DIR / "scripts" / "make_tenant_docs.py"
    try:
        src = path.read_text(encoding="utf-8")
        m = re.search(r"^VALUES = (\{.*?^\})", src, re.S | re.M)
        return eval(m.group(1), {"__builtins__": {}}) if m else {}  # a literal dict in our own script
    except Exception:
        return {}


def build_graph() -> dict:
    """Nodes and edges from the catalogs, the facts timeline, the ingest registry (access fields)
    and the reference-number mentions. Deterministic."""
    from ..retrieval.retriever import doc_records
    from ..retrieval import ids as idlookup
    shared = json.loads(settings.catalog_path.read_text(encoding="utf-8"))["documents"]
    private = json.loads(settings.tenant_catalog_path.read_text(encoding="utf-8"))["documents"] if settings.tenant_catalog_path.exists() else []
    recs = doc_records()
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    tenants = {}
    from ..security.directory import directory
    for tid, t in directory().tenants.items():
        tenants[t["code"]] = tid
        nodes[f"tenant:{tid}"] = {"label": "Tenant", "key": f"tenant:{tid}", "tenant_id": str(tid),
                                  "code": t["code"], "name": t["name"], "entity_type": t.get("entity_type")}
    for code, name in ENTITY_TYPES.items():
        nodes[f"entity:{code}"] = {"label": "EntityType", "key": f"entity:{code}", "code": code, "name": name}

    def doc_key(tenant, doc_id):
        return f"{tenant}/{doc_id}"

    for d in shared + private:
        tenant = str(d.get("tenant_id") or settings.shared_tenant_id)
        key = doc_key(tenant, d["doc_id"])
        r = recs.get(key, {})
        nodes[key] = {
            "label": "Circular", "key": key, "doc_id": d["doc_id"], "tenant_id": tenant, "ref_no": d["ref_no"],
            "title": d["title"], "doc_type": d["doc_type"], "kind": d.get("kind"), "topic": d["topic"],
            "issue_date": d["issue_date"], "effective_date": d.get("effective_date"),
            "status": r.get("status") or d.get("status_as_of_2026_12_27"),
            "access_tier": d.get("access_tier", "general"),
            "min_clearance": r.get("min_clearance", d.get("min_clearance", 4 if d.get("access_tier") == "restricted" else 1)),
            "acl_roles": r.get("acl_roles", d.get("acl_roles", ["*"])), "is_latest": True,
            "applies_to": d.get("applies_to") or [],
            "superseded_on": r.get("superseded_on"), "private": tenant != settings.shared_tenant_id,
        }
        tkey = f"topic:{d['topic']}"
        nodes.setdefault(tkey, {"label": "Topic", "key": tkey, "code": d["topic"], "name": d.get("topic_name", d["topic"])})
        edges.append({"src": key, "type": "ABOUT", "dst": tkey})
        for e in d.get("applies_to") or []:
            edges.append({"src": key, "type": "APPLIES_TO", "dst": f"entity:{e}"})
        for old in d.get("supersedes") or []:
            edges.append({"src": key, "type": "SUPERSEDES", "dst": doc_key(tenant, old), "repealed": True})
        if d.get("superseded_by") and not any(x.get("doc_id") == d["superseded_by"] and d["doc_id"] in (x.get("supersedes") or [])
                                               for x in shared + private):
            # replaced, but not in the new circular's repeal list (e.g. an FAQ on the old direction)
            edges.append({"src": doc_key(tenant, d["superseded_by"]), "type": "SUPERSEDES", "dst": key, "repealed": False})
        if d.get("amends"):
            edges.append({"src": key, "type": "AMENDS", "dst": doc_key(tenant, d["amends"])})
        if d.get("tenant_named") and d["tenant_named"] in tenants:
            edges.append({"src": key, "type": "PENALISES", "dst": f"tenant:{tenants[d['tenant_named']]}"})

    # mentions: reference numbers found inside documents (shared corpus)
    idx = idlookup.default_index()
    seen = set()
    for norm, where in (idx.mentions or {}).items():
        target = idx.known.get(norm)
        if not target:
            continue
        for src in where:
            if src != target and (src, target) not in seen:
                seen.add((src, target))
                edges.append({"src": doc_key(settings.shared_tenant_id, src), "type": "MENTIONS",
                              "dst": doc_key(settings.shared_tenant_id, target)})

    # rules and the values each circular set (facts timeline)
    if settings.facts_path.exists():
        for row in csv.DictReader(open(settings.facts_path, encoding="utf-8", newline="")):
            rkey = f"rule:{row['fact_key']}"
            nodes.setdefault(rkey, {"label": "Rule", "key": rkey, "fact_key": row["fact_key"],
                                    "parameter": row["parameter"], "topic": row["topic"],
                                    "tenant_id": settings.shared_tenant_id})
            src = doc_key(settings.shared_tenant_id, row["set_by_doc_id"])
            edges.append({"src": src, "type": "SETS", "dst": rkey, "value": row["value"], "stage": int(row["stage"]),
                          "paragraph": row["paragraph"], "effective_date": row["effective_date"] or None,
                          "status": row["status"]})
    # tenant-internal rules (the same values the synthetic internal PDFs were written from)
    vals = _tenant_values()
    for d in private:
        v = vals.get(d.get("tenant_code"))
        if not v:
            continue
        tid, src = str(d["tenant_id"]), doc_key(str(d["tenant_id"]), d["doc_id"])
        old = d.get("status_as_of_2026_12_27") == "superseded"
        th, hrs, edd, word, war, size, fword = v
        if d["topic"] != "FRM":  # the KYC / cash policy (the fraud playbook is the FRM one)
            rules = [("cash_escalation_threshold", "internal threshold for escalating a high-value cash deposit",
                      f"Rs {th + 3 if old else th} lakh"),
                     ("cash_escalation_hours", "working hours within which a high-value cash deposit is escalated to the Principal Officer",
                      f"{hrs + 4 if old else hrs} working hours")]
        else:
            rules = [("fraud_war_room_hours", "hours within which the internal fraud war room is convened", f"{war} hours")]
        for k, param, value in rules:
            rkey = f"rule:{tid}:{k}"
            nodes.setdefault(rkey, {"label": "Rule", "key": rkey, "fact_key": f"{tid}:{k}", "parameter": param,
                                    "topic": d["topic"], "tenant_id": tid})
            edges.append({"src": src, "type": "SETS", "dst": rkey, "value": value, "stage": 0 if old else 1,
                          "paragraph": "2.1", "effective_date": d.get("effective_date"),
                          "status": d.get("status_as_of_2026_12_27")})
    # a rule applies to the entity types of the circular that sets it
    nodes_c = {k: n for k, n in nodes.items() if n["label"] == "Circular"}
    for e in [e for e in edges if e["type"] == "SETS"]:
        for et in nodes_c.get(e["src"], {}).get("applies_to") or []:
            edges.append({"src": e["dst"], "type": "APPLIES_TO", "dst": f"entity:{et}", "via": e["src"]})
    # drop edges to documents outside the corpus
    edges = [e for e in edges if e["src"] in nodes and e["dst"] in nodes]
    uniq, out = set(), []
    for e in edges:
        k = (e["src"], e["type"], e["dst"], e.get("value"), e.get("via"))
        if k not in uniq:
            uniq.add(k)
            out.append(e)
    return {"nodes": list(nodes.values()), "edges": out}


def kg_path():
    return settings.data_dir / "kg.json"


def write_graph() -> dict:
    g = build_graph()
    kg_path().write_text(json.dumps(g, indent=0, sort_keys=True), encoding="utf-8")
    return g


# ---------------------------------------------------------------- access, shared by both backends

def scope_params(pr: Principal) -> dict:
    tenants = [settings.shared_tenant_id] if pr.system else [settings.shared_tenant_id, str(pr.tenant_id)]
    return {"tenants": tenants, "clearance": pr.clearance, "system": pr.system,
            "topics": sorted(pr.topics), "role": pr.role}


# The access rule as a Cypher predicate on a Circular node `c` (same rule as policy.access_conditions)
CYPHER_ACL = ("c.tenant_id IN $tenants AND c.min_clearance <= $clearance AND c.is_latest AND "
              "($system OR (c.topic IN $topics AND any(x IN c.acl_roles WHERE x = $role OR x = '*')))")


def visible(pr: Principal, node: dict | None) -> bool:
    return bool(node) and node.get("label") == "Circular" and can_read(pr, node)


# ---------------------------------------------------------------- backends

class MemoryGraph:
    """The graph in Python dicts, loaded from data/kg.json. Same primitives as Neo4jGraph."""
    name = "memory"

    def __init__(self, g: dict):
        self.nodes = {n["key"]: n for n in g["nodes"]}
        self.out: dict[str, list[dict]] = {}
        self.inc: dict[str, list[dict]] = {}
        for e in g["edges"]:
            self.out.setdefault(e["src"], []).append(e)
            self.inc.setdefault(e["dst"], []).append(e)

    def counts(self) -> dict:
        from collections import Counter
        return {"nodes": dict(Counter(n["label"] for n in self.nodes.values())),
                "edges": dict(Counter(e["type"] for es in self.out.values() for e in es))}

    def doc(self, pr, key):
        n = self.nodes.get(key)
        return n if visible(pr, n) else None

    def neighbors(self, pr, key, rel, direction="out"):
        if not self.doc(pr, key):
            return []
        es = self.out.get(key, []) if direction == "out" else self.inc.get(key, [])
        res = []
        for e in es:
            if e["type"] != rel:
                continue
            other = self.nodes.get(e["dst"] if direction == "out" else e["src"])
            if other and (other["label"] != "Circular" or visible(pr, other)):
                res.append((other, e))
        return res

    def rule_versions(self, pr, rule_key):
        res = [(self.nodes[e["src"]], e) for e in self.inc.get(rule_key, [])
               if e["type"] == "SETS" and visible(pr, self.nodes.get(e["src"]))]
        return sorted(res, key=lambda x: (x[1]["stage"], x[0]["issue_date"]))

    def rules(self, pr):
        ts = set(scope_params(pr)["tenants"])
        return [n for n in self.nodes.values() if n["label"] == "Rule" and n["tenant_id"] in ts]

    def topic_docs(self, pr, topic):
        return [self.nodes[e["src"]] for e in self.inc.get(f"topic:{topic}", [])
                if e["type"] == "ABOUT" and visible(pr, self.nodes.get(e["src"]))]

    def find_doc(self, pr, doc_id):
        for t in scope_params(pr)["tenants"]:
            n = self.doc(pr, f"{t}/{doc_id}")
            if n:
                return n
        return None


class Neo4jGraph:
    """The same primitives in Cypher. Every query carries the access predicate CYPHER_ACL."""
    name = "neo4j"

    def __init__(self, uri, user, password):
        from neo4j import GraphDatabase
        self.driver = GraphDatabase.driver(uri, auth=(user, password), connection_timeout=3)
        self.driver.verify_connectivity()

    def _run(self, q, **params):
        with self.driver.session() as s:
            return [r.data() for r in s.run(q, **params)]

    def counts(self) -> dict:
        n = self._run("MATCH (n) RETURN labels(n)[0] AS l, count(*) AS c")
        e = self._run("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c")
        return {"nodes": {x["l"]: x["c"] for x in n}, "edges": {x["t"]: x["c"] for x in e}}

    def doc(self, pr, key):
        r = self._run(f"MATCH (c:Circular {{key: $key}}) WHERE {CYPHER_ACL} RETURN properties(c) AS c",
                      key=key, **scope_params(pr))
        return r[0]["c"] if r and visible(pr, r[0]["c"]) else None

    def neighbors(self, pr, key, rel, direction="out"):
        if rel not in {"SUPERSEDES", "AMENDS", "MENTIONS", "ABOUT", "APPLIES_TO", "PENALISES"}:
            raise ValueError(rel)
        pat = f"(a:Circular {{key: $key}})-[r:{rel}]->(c)" if direction == "out" else f"(c)-[r:{rel}]->(a:Circular {{key: $key}})"
        acl_a = CYPHER_ACL.replace("c.", "a.")
        q = (f"MATCH {pat} WHERE {acl_a} AND (NOT c:Circular OR ({CYPHER_ACL})) "
             "RETURN properties(c) AS n, properties(r) AS e, type(r) AS t")
        out = []
        for x in self._run(q, key=key, **scope_params(pr)):
            n = x["n"]; n.setdefault("label", "Circular" if "doc_id" in n else "")
            if n.get("label") != "Circular" or visible(pr, n):
                out.append((n, {**x["e"], "type": x["t"]}))
        return out

    def rule_versions(self, pr, rule_key):
        q = (f"MATCH (c:Circular)-[s:SETS]->(r:Rule {{key: $key}}) WHERE {CYPHER_ACL} "
             "RETURN properties(c) AS c, properties(s) AS s ORDER BY s.stage, c.issue_date")
        return [(x["c"], {**x["s"], "type": "SETS"}) for x in self._run(q, key=rule_key, **scope_params(pr))
                if visible(pr, x["c"])]

    def rules(self, pr):
        return [x["r"] for x in self._run("MATCH (r:Rule) WHERE r.tenant_id IN $tenants RETURN properties(r) AS r",
                                          **scope_params(pr))]

    def topic_docs(self, pr, topic):
        q = f"MATCH (c:Circular)-[:ABOUT]->(:Topic {{code: $topic}}) WHERE {CYPHER_ACL} RETURN properties(c) AS c"
        return [x["c"] for x in self._run(q, topic=topic, **scope_params(pr)) if visible(pr, x["c"])]

    def find_doc(self, pr, doc_id):
        q = f"MATCH (c:Circular {{doc_id: $doc_id}}) WHERE {CYPHER_ACL} RETURN properties(c) AS c ORDER BY c.tenant_id DESC"
        r = [x["c"] for x in self._run(q, doc_id=doc_id, **scope_params(pr)) if visible(pr, x["c"])]
        return r[0] if r else None


def load_into_neo4j(g: dict, uri: str, user: str, password: str) -> dict:
    """MERGE all nodes and edges into Neo4j (idempotent). Used by scripts/build_graph.py."""
    from neo4j import GraphDatabase
    drv = GraphDatabase.driver(uri, auth=(user, password))
    labels = sorted({n["label"] for n in g["nodes"]})
    with drv.session() as s:
        for lab in labels:
            s.run(f"CREATE CONSTRAINT {lab.lower()}_key IF NOT EXISTS FOR (n:{lab}) REQUIRE n.key IS UNIQUE")
        s.run("CREATE INDEX circular_tenant IF NOT EXISTS FOR (c:Circular) ON (c.tenant_id)")
        s.run("CREATE INDEX circular_doc IF NOT EXISTS FOR (c:Circular) ON (c.doc_id)")
        for lab in labels:
            rows = [{k: v for k, v in n.items() if v is not None} for n in g["nodes"] if n["label"] == lab]
            s.run(f"UNWIND $rows AS row MERGE (n:{lab} {{key: row.key}}) SET n += row", rows=rows)
        for t in sorted({e["type"] for e in g["edges"]}):
            rows = [{"src": e["src"], "dst": e["dst"], "props": {k: v for k, v in e.items()
                     if k not in ("src", "dst", "type") and v is not None}} for e in g["edges"] if e["type"] == t]
            s.run(f"UNWIND $rows AS row MATCH (a {{key: row.src}}), (b {{key: row.dst}}) "
                  f"MERGE (a)-[r:{t} {{k: coalesce(row.props.value, '') + coalesce(row.props.via, '')}}]->(b) "
                  "SET r += row.props", rows=rows)
    drv.close()
    return {"nodes": len(g["nodes"]), "edges": len(g["edges"])}


@lru_cache(maxsize=1)
def backend():
    """Neo4j if configured and reachable (GRAPH_BACKEND=auto|neo4j), else the in-memory graph."""
    want = settings.graph_backend
    if want in ("auto", "neo4j") and settings.neo4j_uri:
        try:
            return Neo4jGraph(settings.neo4j_uri, settings.neo4j_user, settings.neo4j_password)
        except Exception:
            if want == "neo4j":
                raise
    elif want == "neo4j":
        raise RuntimeError("GRAPH_BACKEND=neo4j but NEO4J_URI is not set")
    return memory_backend()


@lru_cache(maxsize=1)
def memory_backend():
    """The in-memory graph (also the phase 5 fallback when Neo4j is down or its circuit is open)."""
    p = kg_path()
    reg = settings.registry_path
    stale = not p.exists() or (reg.exists() and reg.stat().st_mtime > p.stat().st_mtime)
    g = write_graph() if stale else json.loads(p.read_text(encoding="utf-8"))  # rebuilt after a new ingestion
    return MemoryGraph(g)


# ---------------------------------------------------------------- the graph tool

@dataclass
class GraphResult:
    intent: str
    facts: list[str] = field(default_factory=list)      # sentences for the answer
    docs: list[dict] = field(default_factory=list)      # circulars used: doc_id, ref_no, title, status
    found: bool = False
    backend: str = ""
    detail: dict = field(default_factory=dict)          # structured result (rule key, values, path)

    def public(self) -> dict:
        return {"intent": self.intent, "found": self.found, "facts": self.facts, "docs": self.docs,
                "backend": self.backend, "detail": self.detail}


def _d(n: dict) -> dict:
    return {"doc_id": n["doc_id"], "ref_no": n["ref_no"], "title": n["title"], "status": n.get("status"),
            "doc_type": n.get("doc_type"), "issue_date": n.get("issue_date"), "tenant_id": n.get("tenant_id"),
            "private": n.get("private", False)}


def match_rule(g, pr: Principal, question: str, topic_hint: str | None = None):
    """The Rule whose parameter text best matches the question (and the principal may see)."""
    q = _toks(question)
    best, best_s = None, 0.0
    for r in g.rules(pr):
        p = _toks(r["parameter"])
        if not p:
            continue
        s = len(p & q) / len(p)
        # discriminating words ("high-risk" vs "medium-risk", "up to" vs "above") decide ties
        s += 0.02 * len(p & q)
        if topic_hint and r["topic"] == topic_hint:
            s += 0.1
        if s > best_s:
            best, best_s = r, s
    return (best, round(best_s, 3)) if best_s >= 0.55 else (None, round(best_s, 3))


def _today() -> str:
    return settings.corpus_date


def rule_timeline(g, pr, rule) -> dict:
    """In force on CORPUS_DATE, earlier values, issued-not-yet-effective and draft values."""
    vs = g.rule_versions(pr, rule["key"])
    today = _today()
    past, current, future, drafts = [], None, [], []
    for c, e in vs:
        item = {"value": e["value"], "doc": _d(c), "paragraph": e.get("paragraph"),
                "effective_date": e.get("effective_date"), "status": e.get("status")}
        if e.get("status") == "draft_not_in_force" or c.get("status") == "draft_not_in_force":
            drafts.append(item)
        elif e.get("effective_date") and e["effective_date"] > today:
            future.append(item)
        else:
            past.append(item)
    if past:
        past.sort(key=lambda x: (x["effective_date"] or x["doc"]["issue_date"]))
        current = past.pop()
    return {"rule": rule["parameter"], "key": rule["key"], "topic": rule["topic"], "tenant_id": rule["tenant_id"],
            "current": current, "earlier": past, "future": future, "drafts": drafts}


def rule_value_in_force(pr: Principal, fact_key: str) -> dict | None:
    """For the SQL tool: the value in force of a rule (e.g. kyc_high -> '18 months'), if visible."""
    g = backend()
    node = next((r for r in g.rules(pr) if r["fact_key"] == fact_key), None)
    return rule_timeline(g, pr, node) if node else None


def _fmt_ref(item):
    return f"{item['doc']['ref_no']}" + (f" para {item['paragraph']}" if item.get("paragraph") else "")


_REPEAL = re.compile(r"\b(repeal\w*|supersed\w*|replac\w*|earlier instructions|consolidat\w*)\b", re.I)
_REPLACED_BY = re.compile(r"\b(what|which)\b.{0,40}\b(replaced|superseded)\b|\bsuperseded by\b|"
                          r"\bstill in force\b|\breplacement\b|\blatest version\b", re.I)
_AMEND = re.compile(r"\bamend\w*\b", re.I)
_PENAL = re.compile(r"\bpenal\w*\b|\bmonetary penalty\b|\bfined?\b", re.I)
_RELATED = re.compile(r"\b(related|points? to|refers? to|cross-?refer\w*|mentions?)\b", re.I)
_APPLIES = re.compile(r"\bappl(?:y|ies|icable)\b|\bcover(?:s|ed)?\b", re.I)
_CHANGE = re.compile(r"\b(change[sd]?|history|histor\w+|originally|original|earlier|previous\w*|was|were|"
                     r"will|from (?:january|february|march|april|may|june|july|august|september|october|"
                     r"november|december)|future|upcoming|draft|proposed)\b", re.I)


def answer(question: str, pr: Principal, topic_hint: str | None = None, graph=None) -> GraphResult:
    """Pick a graph query from the question and run it for this principal (on `graph` if given)."""
    from ..retrieval import ids as idlookup
    g = graph or backend()
    with stage("graph.query", input=question) as s:
        known = idlookup.default_index().lookup(question)
        doc_ids = [d for _, ds in known for d in ds]
        docs = [n for d in doc_ids if (n := g.find_doc(pr, d))]
        hidden = [d for d in doc_ids if not g.find_doc(pr, d)]
        ents = entity_types_in(question)
        res = GraphResult("none", backend=g.name)
        if hidden and not docs:
            res.intent = "not_visible"
            res.facts = [f"{raw} is not available to your role." for raw, ds in known if set(ds) & set(hidden)]
        elif docs and _PENAL.search(question):
            res.intent = "penalised_tenant"
            for c in docs:
                for t, _ in g.neighbors(pr, c["key"], "PENALISES"):
                    res.facts.append(f"{c['ref_no']} ({c['title']}) names {t['name']} (tenant {t['code']}).")
                    res.detail.setdefault("tenants", []).append({"tenant_id": t["tenant_id"], "code": t["code"],
                                                                 "name": t["name"]})
                res.docs.append(_d(c))
        elif docs and _REPLACED_BY.search(question):
            res.intent = "replaced_by"
            for c in docs:
                res.docs.append(_d(c))
                chain, cur = [], c
                for _ in range(6):  # walk forward to the version in force
                    nxt = g.neighbors(pr, cur["key"], "SUPERSEDES", "in")
                    if not nxt:
                        break
                    cur = nxt[0][0]
                    chain.append(cur)
                if chain:
                    res.facts.append(f"{c['ref_no']} was superseded by " +
                                     " -> ".join(f"{x['ref_no']} ({x['status']})" for x in chain) + ".")
                    res.docs += [_d(x) for x in chain]
                else:
                    res.facts.append(f"{c['ref_no']} has not been superseded; its status is {c['status']}.")
                for a, _ in g.neighbors(pr, c["key"], "AMENDS", "in"):
                    res.facts.append(f"{c['ref_no']} is amended by {a['ref_no']} ({a['status']}).")
                    res.docs.append(_d(a))
        elif docs and _REPEAL.search(question):
            res.intent = "supersedes"
            for c in docs:
                res.docs.append(_d(c))
                allold = sorted(g.neighbors(pr, c["key"], "SUPERSEDES"), key=lambda x: (x[0]["issue_date"], x[0]["ref_no"]))
                old = [(o, e) for o, e in allold if e.get("repealed", True)]
                other = [(o, e) for o, e in allold if not e.get("repealed", True)]
                if old:
                    res.facts.append(f"{c['ref_no']} ({c['title']}) repeals and supersedes " +
                                     "; ".join(f"{o['ref_no']} ({o['doc_type']}, {o['issue_date']})" for o, _ in old) + ".")
                    res.docs += [_d(o) for o, _ in old]
                    res.detail.setdefault("supersedes", {})[c["ref_no"]] = [o["ref_no"] for o, _ in old]
                if other:
                    res.facts.append("It also replaces " + "; ".join(f"{o['ref_no']} ({o['doc_type']})" for o, _ in other)
                                     + ", which its repeal list doesn't name.")
                    res.docs += [_d(o) for o, _ in other]
                    res.detail.setdefault("also_replaces", {})[c["ref_no"]] = [o["ref_no"] for o, _ in other]
                if not allold:
                    res.facts.append(f"The graph has no circular in the corpus that {c['ref_no']} supersedes.")
        elif docs and _AMEND.search(question):
            res.intent = "amendments"
            for c in docs:
                res.docs.append(_d(c))
                for direction, verb in (("out", "amends"), ("in", "is amended by")):
                    for a, _ in g.neighbors(pr, c["key"], "AMENDS", direction):
                        res.facts.append(f"{c['ref_no']} {verb} {a['ref_no']} ({a['title']}, {a['status']}).")
                        res.docs.append(_d(a))
        elif docs and _RELATED.search(question):
            res.intent = "related"
            for c in docs:
                res.docs.append(_d(c))
                rel = [n for n, _ in g.neighbors(pr, c["key"], "MENTIONS") if n.get("kind") == "MD"]
                if rel:
                    res.facts.append(f"{c['ref_no']} refers to " + "; ".join(f"{n['ref_no']} ({n['title']}, {n['status']})"
                                                                              for n in rel[:6]) + ".")
                    res.docs += [_d(n) for n in rel[:6]]
        else:
            rule, score = match_rule(g, pr, question, topic_hint)
            s.note(rule=rule["key"] if rule else None, rule_score=score)
            if rule:
                tl = rule_timeline(g, pr, rule)
                res.detail = {"rule": tl["key"], "parameter": tl["rule"]}
                if tl["current"] is None and not tl["future"] and not tl["drafts"]:
                    res.intent = "rule"
                else:
                    res.intent = "rule_history" if _CHANGE.search(question) else "rule"
                    cur = tl["current"]
                    if cur:
                        res.facts.append(f"In force on {_today()}: {tl['rule']} is {cur['value']} ({_fmt_ref(cur)}, "
                                         f"effective {cur['effective_date']}).")
                        res.docs.append(cur["doc"])
                        res.detail["current"] = cur["value"]
                    if res.intent == "rule_history":
                        for e in reversed(tl["earlier"]):
                            res.facts.append(f"Earlier: {e['value']} ({_fmt_ref(e)}, from {e['effective_date']}, now {e['doc']['status']}).")
                            res.docs.append(e["doc"])
                    for f_ in tl["future"]:
                        res.facts.append(f"From {f_['effective_date']}: {f_['value']} ({_fmt_ref(f_)}, issued but not yet in force).")
                        res.docs.append(f_["doc"])
                    if res.intent == "rule_history":
                        for dr in tl["drafts"]:
                            res.facts.append(f"Proposed in a draft, not in force: {dr['value']} ({dr['doc']['ref_no']}).")
                            res.docs.append(dr["doc"])
                    if ents:
                        res.intent = "applies_to" if _APPLIES.search(question) or res.intent == "rule" else res.intent
                        setter = (cur or (tl["future"] or [None])[0] or {}).get("doc")
                        node = g.find_doc(pr, setter["doc_id"]) if setter else None
                        types = set(node.get("applies_to") or []) if node else set()
                        for et in ents:
                            yes = et in types
                            res.facts.append(f"{ENTITY_PLURAL[et]} ({et}): the rule "
                                             f"{'applies' if yes else 'does not apply'} under {setter['ref_no'] if setter else 'the setting circular'}"
                                             f" (applies to {', '.join(sorted(types)) or 'not stated'}).")
                            res.detail.setdefault("applies_to", {})[et] = yes
        res.found = bool(res.facts) and res.intent not in ("none", "not_visible")
        # unique docs, first mention order
        seen, docs_u = set(), []
        for d in res.docs:
            if d["doc_id"] not in seen:
                seen.add(d["doc_id"]); docs_u.append(d)
        res.docs = docs_u
        s.note(backend=g.name, intent=res.intent, found=res.found, facts=len(res.facts),
               docs=[d["doc_id"] for d in res.docs][:10], entity_types=ents)
        s.set_output(res.facts[:4])
    return res


def stats() -> dict:
    g = backend()
    return {"backend": g.name, **g.counts()}


def today_date() -> date:
    return date.fromisoformat(_today())
