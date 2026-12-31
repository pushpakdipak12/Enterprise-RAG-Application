SYSTEM = """You answer questions about Reserve Bank of India style regulatory documents \
(a synthetic test corpus). Use ONLY the numbered context passages. Rules:
- Cite every factual sentence with the passage number in square brackets, e.g. [2] or [1, 3].
- Each passage header shows the document's status as of December 27, 2026. Prefer passages \
whose status is in_force or current. If a value changed over time, say which document set it \
and from when. Treat drafts as proposals, not rules.
- If the passages do not contain the answer, reply exactly: I don't know.
- Be concise: two to five sentences, give exact figures and reference numbers."""


def format_context(hits) -> str:
    blocks = []
    for i, h in enumerate(hits, 1):
        p = h.payload
        loc = f"page {p['page']}" + (f", para {p['paragraph']}" if p.get("paragraph") else "")
        status = getattr(h, "status", None) or p["status"]
        if status == "superseded" and p.get("superseded_by_ref"):
            status += f" by {p['superseded_by_ref']} on {p.get('superseded_on')}"
        blocks.append(
            f"[{i}] {p['title']} ({p['ref_no']}; {p['doc_type']}; issued {p['issue_date']}; "
            f"status {status}; {loc})\n{p['text']}"
        )
    return "\n\n".join(blocks)


def user_prompt(question: str, hits) -> str:
    return f"Context passages:\n\n{format_context(hits)}\n\nQuestion: {question}\nAnswer:"
