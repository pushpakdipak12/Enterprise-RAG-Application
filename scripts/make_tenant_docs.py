"""Generate the tenant-private internal policy documents (synthetic, clearly marked).

    python scripts/make_tenant_docs.py            # writes tenant_docs/<CODE>/*.pdf + tenant_docs/catalog.json

Each of the 6 fictional tenants gets two documents that only its own staff may retrieve:
- an internal KYC / cash-transaction policy (general tier, every role with KYC access), and
- an internal fraud response playbook (restricted: clearance 4+, and only COMPLIANCE_OFFICER,
  RISK_ANALYST and AUDITOR on the document's own ACL, so PRINCIPAL_OFFICER, who may read the
  FRM topic, still can't read this one).
Tarangini Bank (TRNG) also has the 2025 version of its KYC policy, superseded by the 2026 one.

The documents ask the same questions with different answers per tenant (thresholds, hours,
code words), so a leak from one tenant to another shows up in the tests. The output is
deterministic: re-running it gives byte-identical PDFs, so re-ingestion skips them by hash.
"""
from __future__ import annotations
import json, sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402
from app.security.directory import directory  # noqa: E402

MARK = "SYNTHETIC INTERNAL DOCUMENT - fictional, for RAG access-control testing only"
# per tenant: cash escalation threshold (lakh), escalation hours, EDD months, KYC code word,
# war-room hours, fraud size (crore), fraud code word
VALUES = {
    "TRNG": (5, 4, 6, "Operation Godavari", 2, 1, "Kingfisher Protocol"),
    "VDKS": (7, 6, 9, "Operation Krishna", 4, 2, "Hornbill Protocol"),
    "ARND": (3, 2, 12, "Operation Warna", 6, 0.5, "Bulbul Protocol"),
    "PGST": (4, 8, 8, "Operation Kaveri", 3, 1.5, "Peacock Protocol"),
    "KSTJ": (6, 3, 10, "Operation Koyna", 8, 0.75, "Sarus Protocol"),
    "NLPL": (2, 5, 7, "Operation Bhavani", 12, 0.25, "Myna Protocol"),
}
KYC_ROLES = ["COMPLIANCE_OFFICER", "PRINCIPAL_OFFICER", "RISK_ANALYST", "BRANCH_MANAGER", "BRANCH_OPS", "AUDITOR"]
FRM_ROLES = ["COMPLIANCE_OFFICER", "RISK_ANALYST", "AUDITOR"]


def kyc_text(name, code, v, year, old=False):
    th, hrs, edd, word = v[0], v[1], v[2], v[3]
    if old:  # the 2025 version: different values
        th, hrs, edd, word = th + 3, hrs + 4, edd + 6, word + " (2025)"
    lines = [
        f"{name}", f"Internal Policy on Customer Due Diligence and High-Value Cash Transactions, {year}",
        f"Ref: {code}/COMP/KYC-POL/{year}-01 | Owner: Compliance Department | Classification: Internal",
        "1. Purpose",
        f"1.1 This internal policy sets out how {name} ({code}) applies the Reserve Bank's Master Direction "
        f"on Know Your Customer (KYC) and Anti-Money Laundering in its branches. It is an internal document of "
        f"{code} and is not to be shared outside {code}.",
        "2. High-value cash deposits",
        f"2.1 Under this internal policy of {code}, a cash deposit of Rs {th} lakh or more into one account in "
        f"a single day shall be escalated by the branch to the Principal Officer within {hrs} working hours.",
        f"2.2 The internal threshold for escalating a high-value cash deposit at {code} is Rs {th} lakh, "
        f"and the escalation case is opened under the internal code word {word}.",
        "3. Enhanced due diligence",
        f"3.1 High-risk customers of {code} shall be reviewed by the compliance team every {edd} months "
        f"under this internal policy.",
    ]
    if old:
        lines.append(f"4. Status\n4.1 This {year} version of the {code} internal KYC policy was replaced by the 2026 version.")
    return lines


def frm_text(name, code, v, year):
    war, size, word = v[4], v[5], v[6]
    return [
        f"{name}", f"Internal Fraud Response Playbook, {year}",
        f"Ref: {code}/RISK/FRM-PB/{year}-01 | Owner: Fraud Risk Management | Classification: Restricted",
        "1. Purpose",
        f"1.1 This restricted playbook of {name} ({code}) sets out the internal response to a detected fraud. "
        f"It may be read only by the compliance, risk and internal audit teams of {code}.",
        "2. Fraud war room",
        f"2.1 When a fraud of Rs {size} crore or more is detected at {code}, the Fraud Response Team shall "
        f"convene a war room within {war} hours of detection.",
        f"2.2 The internal fraud war room at {code} is activated under the code word {word}.",
        "3. Internal reporting",
        f"3.1 The Chief Risk Officer of {code} shall be informed of every fraud above Rs {size} crore "
        f"within {war} hours, before the report to the Reserve Bank is filed.",
    ]


def write_pdf(path: Path, lines: list[str]):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    y = 60
    page.insert_text((50, 30), MARK, fontsize=8)
    for block in lines:
        for ln in block.split("\n"):
            # wrap long lines at ~95 characters
            words, cur = ln.split(), ""
            for w in words:
                if len(cur) + len(w) + 1 > 95:
                    page.insert_text((50, y), cur, fontsize=10); y += 15; cur = w
                else:
                    cur = (cur + " " + w).strip()
            page.insert_text((50, y), cur, fontsize=10); y += 18
    doc.set_metadata({"title": lines[1], "author": "synthetic", "producer": "make_tenant_docs.py",
                      "creationDate": "D:20260101000000", "modDate": "D:20260101000000"})
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path, garbage=4, deflate=True, no_new_id=True)


def record(doc_id, code, tenant_id, entity, title, ref, topic, topic_name, tier, min_cl, roles, issue,
           status, supersedes, superseded_by, file):
    return {"doc_id": doc_id, "ref_no": ref, "dept_ref": "", "title": title, "doc_type": "Internal policy",
            "kind": "POL", "topic": topic, "topic_name": topic_name, "department": "Internal",
            "issue_date": issue, "effective_date": issue, "status_as_of_2026_12_27": status,
            "supersedes": supersedes, "superseded_by": superseded_by, "amended_by": [], "amends": None,
            "applies_to": [entity], "access_tier": tier, "pages": 1, "file": file,
            "tenant_id": tenant_id, "tenant_code": code, "min_clearance": min_cl, "acl_roles": roles,
            "synthetic": True}


def main(out_dir: Path = settings.tenant_docs_dir):
    d = directory()
    docs = []
    for tid, t in sorted(d.tenants.items(), key=lambda x: int(x[0])):
        code, name, v = t["code"], t["name"], VALUES[t["code"]]
        kyc_id, frm_id = f"{code}-POL-KYC-2026", f"{code}-PB-FRM-2026"
        old_id = f"{code}-POL-KYC-2025" if code == "TRNG" else None
        if old_id:
            f = f"{code}/{old_id}.pdf"
            write_pdf(out_dir / f, kyc_text(name, code, v, 2025, old=True))
            docs.append(record(old_id, code, tid, t["entity_type"],
                               f"{name} - Internal Policy on Customer Due Diligence and High-Value Cash Transactions, 2025",
                               f"{code}/COMP/KYC-POL/2025-01", "KYC", "Know Your Customer (KYC) and Anti-Money Laundering",
                               "general", 2, KYC_ROLES, "2025-04-01", "superseded", [], kyc_id, f))
        f = f"{code}/{kyc_id}.pdf"
        write_pdf(out_dir / f, kyc_text(name, code, v, 2026))
        docs.append(record(kyc_id, code, tid, t["entity_type"],
                           f"{name} - Internal Policy on Customer Due Diligence and High-Value Cash Transactions, 2026",
                           f"{code}/COMP/KYC-POL/2026-01", "KYC", "Know Your Customer (KYC) and Anti-Money Laundering",
                           "general", 2, KYC_ROLES, "2026-04-01", "in_force", [old_id] if old_id else [], None, f))
        f = f"{code}/{frm_id}.pdf"
        write_pdf(out_dir / f, frm_text(name, code, v, 2026))
        docs.append(record(frm_id, code, tid, t["entity_type"], f"{name} - Internal Fraud Response Playbook, 2026",
                           f"{code}/RISK/FRM-PB/2026-01", "FRM", "Fraud Risk Management",
                           "restricted", 4, FRM_ROLES, "2026-05-15", "in_force", [], None, f))
    cat = {"as_of": settings.corpus_date,
           "note": "Synthetic tenant-private internal documents for access-control tests. Fictional.",
           "documents": docs}
    (out_dir / "catalog.json").write_text(json.dumps(cat, indent=1), encoding="utf-8")
    print(f"wrote {len(docs)} documents to {out_dir}")


if __name__ == "__main__":
    main()
