"""Writes ../README.md from the catalog, facts timeline, row counts and QA set."""
import csv
import json
import os
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

cat = json.load(open(os.path.join(ROOT, "docs", "catalog.json")))["documents"]
byid = {d["doc_id"]: d for d in cat}
counts = json.load(open(os.path.join(ROOT, "sql", "data", "_row_counts.json")))
qa = [json.loads(l) for l in open(os.path.join(ROOT, "eval", "qa_testset.jsonl"))]
facts = list(csv.DictReader(open(os.path.join(ROOT, "docs", "facts_timeline.csv"))))

TABLE_DESC = {
    "tenants": "6 fictional banks/NBFCs (SCB, SFB, UCB, two NBFCs, payments bank)",
    "roles": "10 roles with clearance levels, used for permission checks",
    "rag_documents": "metadata for every PDF: ref no, type, dates, status, supersession, access tier",
    "tenant_document_acl": "which role of which tenant may retrieve which topic",
    "branches": "branches with synthetic IFSC-like codes (contain SYN)",
    "app_users": "employees with roles and departments",
    "customers": "KYC fields (masked PAN/Aadhaar), risk category, KYC update dates",
    "kyc_documents": "documents verified per customer (masked numbers)",
    "accounts": "savings, current, deposits, PPI wallets",
    "lending_service_providers": "LSPs / digital lending apps per tenant",
    "loans": "branch, digital, LSP and co-lending loans with KFS, cooling-off, DPD, asset class",
    "loan_repayments": "EMI schedule and payments, including third-party payers",
    "cards": "debit and credit cards, closure requests and closure dates",
    "transactions": "UPI, UPI Lite, IMPS, NEFT, RTGS, cash, card, ATM, NACH (Jul 2025 to Dec 2026)",
    "fraud_alerts": "alerts raised by rules that cite the synthetic documents (regulatory_ref)",
    "regulatory_reports": "CTR, STR, FMR, cyber incident and other returns with due/submitted dates",
    "complaints": "grievances with escalation to Internal Ombudsman / RBI Ombudsman",
    "aa_consents": "Account Aggregator consent artefacts",
    "audit_log": "user actions incl. RAG queries allowed/denied (IPs from documentation ranges)",
}

kinds = Counter(d["doc_type"] for d in cat)
status = Counter(d["status_as_of_2026_12_27"] for d in cat)
pages = sum(d["pages"] for d in cat)
rows_total = sum(counts.values())

L = []
L.append("# Synthetic RBI-style corpus and bank database for RAG testing\n")
L.append("> **Synthetic data.** None of these documents were issued by the Reserve Bank of India. Every page carries a footer saying so, every reference number contains `SYN`, signatories and banks are invented, and no RBI logo is used. Customer data is fake: masked PAN/Aadhaar, +91 55xxx phone numbers (an unused prefix), example.com emails and documentation-range IP addresses.\n")
L.append(f"**Contents:** {len(cat)} PDFs ({pages} pages) across 18 topics, and a multi-tenant Postgres database with {len(counts)} tables and {rows_total:,} rows. Status of every document is computed as of **December 27, 2026**.\n")
L.append("## Folder layout\n")
L.append("| Path | What it is |\n|---|---|")
for p, w in [("docs/*.pdf", "the documents"), ("docs/catalog.json, docs/catalog.csv", "metadata for every document (ids, refs, dates, status, supersedes / superseded_by / amends, access tier, pages)"),
             ("docs/facts_timeline.csv", "ground truth: each regulatory parameter, its value at every version, and the document and paragraph that set it"),
             ("eval/qa_testset.jsonl", f"{len(qa)} test questions with expected answers and source doc ids"),
             ("sql/schema.sql", "tables, constraints, indexes, helper views and row-level security"), ("sql/data/*.csv", "seed data"),
             ("sql/load.sql, sql/load_db.sh, sql/checks.sql", "loader and sanity checks"), ("scripts/", "generators (rerun to rebuild everything)")]:
    L.append(f"| `{p}` | {w} |")
L.append("\n## Rebuild and load\n")
L.append("```bash\npython3 -m pip install reportlab faker\ncd scripts\npython3 gen_docs.py   # PDFs, catalog, facts timeline, QA set\npython3 gen_sql.py    # CSVs and sql/load.sql\npython3 make_readme.py\ncd ../sql\ncreatedb ragbank\nbash load_db.sh postgresql://localhost/ragbank   # schema + data + checks\n```\n")
L.append("The schema lives in the `bank` schema. For tenant isolation, connect as a role granted `app_reader` and run `SET app.tenant_id = '3';` before querying; row-level security then shows only that tenant's rows. Table owners and superusers bypass RLS.\n")
L.append("## How the documents are organised\n")
L.append("Each of the 18 topics has a version chain, so retrieval has to pick the right version:\n")
L.append("1. **Master Direction (2022)** - the original framework (stage 0).\n2. **Amendment circular or Notification (2023)** - changes some limits (stage 1).\n3. **FAQ (2023)** and **Circular with additional instructions (2024)**.\n4. **Master Circulars (July 2023, July 2024)** for INT, FPC and PSL; the 2024 one supersedes the 2023 one.\n5. **Master Direction (2025)** - consolidates everything and repeals the 2022 MD, the amendment, the circular and the master circulars, with revised limits (stage 2).\n6. **2026 amendment** for DL, KYC, PPI, CSITE, FRM, GRV, CIC (stage 3). Issued but **not yet in force** on Dec 27, 2026: " + ", ".join(f"{d['topic']} ({d['ref_no']}, from {d['effective_date']})" for d in cat if d['status_as_of_2026_12_27'] == 'issued_not_yet_effective') + ".\n7. **Draft for public comments (late 2026)** for KYC, UPI, PSL, PA, NBFC, AA - proposed values that are **not in force**.\n8. **Press releases** - Master Direction launches, statistics, and monetary penalties on the fictional tenants that also exist in the database.\n")
L.append("Documents cross-reference each other (related Master Directions, repeal lists, paragraph numbers). Appendices also list older circulars (2014-2021) that are *not* in the corpus, for no-answer tests. FRM, CSITE and OUT documents have access tier `restricted`.\n")
L.append(f"Document types: " + ", ".join(f"{k} {v}" for k, v in kinds.most_common()) + ".  ")
L.append(f"Status: " + ", ".join(f"{k} {v}" for k, v in status.most_common()) + ".\n")
L.append("The file `RBI_SYN-147_digital_lending_amendment.pdf` at the top of this folder is the first hand-made sample. The corpus version of the same circular is `docs/SYNDOC-127_...pdf`, which cites the 2025 Master Direction by its corpus reference RBI/2025-26/SYN-041.\n")

L.append("## Values in force on December 27, 2026 (selected)\n")
L.append("| Topic | Parameter | Value in force | Set by | Next change |\n|---|---|---|---|---|")
pick = {("DL", "cool_short"), ("DL", "single_credit"), ("KYC", "kyc_high"), ("KYC", "str_time"), ("UPI", "lite_txn"), ("PPI", "full_out"), ("FRM", "fmr_days"),
        ("CSITE", "incident"), ("GRV", "io_escalate"), ("CIC", "submit"), ("PSL", "house_metro"), ("CC", "close_days")}
by = {}
for f in facts:
    by.setdefault((f["topic"], f["fact_key"]), []).append(f)
for (tp, k) in sorted(pick):
    rows = sorted(by[(tp, k)], key=lambda x: int(x["stage"]))
    live = [r for r in rows if r["status"] in ("in_force", "superseded") and int(r["stage"]) <= 3 and r["status"] != "superseded"] or rows
    cur = [r for r in rows if r["status"] == "in_force"]
    cur = cur[-1] if cur else rows[0]
    nxt = [r for r in rows if r["status"] in ("issued_not_yet_effective", "draft_not_in_force")]
    nx = "; ".join(f"{r['value']} ({'from ' + r['effective_date'] if r['status'] == 'issued_not_yet_effective' else 'draft'}, {r['set_by_ref_no']})" for r in nxt) or "-"
    L.append(f"| {tp} | {cur['parameter']} | {cur['value']} | {cur['set_by_ref_no']} para {cur['paragraph'] or '-'} | {nx} |")
L.append("\nThe full history of all parameters is in `docs/facts_timeline.csv`.\n")

L.append("## Document list\n")
L.append("| ID | Reference | Type | Topic | Issued | Pages | Status | Supersedes / amends |\n|---|---|---|---|---|---|---|---|")
for d in cat:
    rel = []
    if d["supersedes"]:
        rel.append("supersedes " + ", ".join(d["supersedes"]))
    if d["amends"]:
        rel.append("amends " + d["amends"])
    L.append(f"| {d['doc_id']} | {d['ref_no']} | {d['doc_type']} | {d['topic']} | {d['issue_date']} | {d['pages']} | {d['status_as_of_2026_12_27']} | {'; '.join(rel) or '-'} |")
L.append("\nTitles are in `docs/catalog.csv`. Topic codes: AA account aggregators, CC cards, CIC credit information, CLM co-lending, CSITE IT/cyber security, DATA payment data storage, DL digital lending, FPC fair practices and recovery agents, FRM fraud risk management, GRV grievance redressal, INT interest rates, KYC KYC/AML, NBFC scale based regulation, OUT IT outsourcing, PA payment aggregators, PPI prepaid instruments, PSL priority sector lending, UPI.\n")

L.append("## Database tables\n")
L.append("| Table | Rows | Contents |\n|---|---|---|")
for t, n in counts.items():
    L.append(f"| {t} | {n:,} | {TABLE_DESC.get(t, '')} |")
L.append("\nEvery tenant table has `tenant_id`, foreign keys and indexes. Helper views: `v_digital_loan_large_credits`, `v_kyc_overdue`, `v_cash_ctr_candidates`, `v_complaints_past_tat`.\n")
L.append("Planted cases that line up with the documents: UPI/IMPS credits into digital-loan accounts between Rs 2 lakh and Rs 5 lakh (flagged only under the 2027 rule) and above Rs 5 lakh (flagged under the rule in force); bursts of credits for the 30-day cumulative rule; cash deposits above Rs 10 lakh, single and split across a month (CTR); UPI Lite payments above the per-transaction limit; payments right after a device change; overdue high-risk KYC; credit-card closures later than 7 working days; property documents released more than 30 days after closure; third-party loan repayments; loans exited in the cooling-off period; complaints past 30 days; overdue regulatory returns.\n")

L.append("## Sample questions\n")
cats = {}
for x in qa:
    cats.setdefault(x["category"], []).append(x)
for c, xs in cats.items():
    x = xs[0]
    L.append(f"- **{c}**: {x['question']}  \n  Expected: {x['expected_answer']}")
L.append(f"\nAll {len(qa)} questions, with categories exact_id, versioning_current, versioning_history, versioning_future, supersession, draft_vs_in_force, cross_document, no_answer, sql_plus_document, follow_up and permission, are in `eval/qa_testset.jsonl`.\n")
L.append("## Limits\n")
L.append("- Content is template-based: documents of the same type share structure and some generic paragraphs, while topic sections, limits, dates, references and tables differ. It is realistic enough for retrieval and versioning tests, not for legal reading.\n- Values and rules are invented. Do not use them as real RBI requirements.\n- Transactions cover July 2025 to December 2026 and are not a full ledger; balances are approximate.\n")
open(os.path.join(ROOT, "README.md"), "w").write("\n".join(L))
print("README written,", len(L), "lines")
