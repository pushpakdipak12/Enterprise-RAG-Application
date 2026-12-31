"""Generates the synthetic RBI-style PDF corpus, the catalog and the QA test set.

Run:  python3 gen_docs.py            (writes ../docs, ../eval)
Every page carries a footer stating the document is synthetic and not issued by
the Reserve Bank of India. Reference numbers contain 'SYN'. No logos are used.
"""
import csv
import datetime as dt
import json
import os
import re
import sys
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

import generic_text as G
from catalog import AS_OF, TOPIC, TOPICS, build_catalog, find, fmt_date, fy, rng_for
from tenants import TENANTS

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DOCS = os.path.join(ROOT, "docs")
EVAL = os.path.join(ROOT, "eval")
FOOTER = ("SYNTHETIC DOCUMENT - generated for RAG testing only. Not issued by the Reserve Bank of India. "
          "Reference numbers, names and contents are fictional.")

# ----------------------------------------------------------------- formatting

def inr(n):
    s = str(int(n))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def num(v):
    return str(int(v)) if float(v).is_integer() else str(v)


def fmt(kind, v):
    if v is None:
        return None
    if kind == "rs":
        return f"Rs {inr(v)}"
    if kind == "crore":
        return f"Rs {inr(v)} crore"
    if kind == "lakh":
        return f"Rs {num(v)} lakh"
    if kind == "pct":
        return f"{num(v)} per cent"
    units = dict(days=("day", "days"), wdays=("working day", "working days"), hours=("hour", "hours"),
                 minutes=("minute", "minutes"), months=("month", "months"), years=("year", "years"))
    if kind in units:
        return f"{num(v)} {units[kind][0] if v == 1 else units[kind][1]}"
    return str(v)


def fact_val(t, key, stage):
    f = t["facts"][key]
    return fmt(f["kind"], f["values"][stage])


KEY_RE = re.compile(r"\{(\w+)\}")


def fill(tmpl, t, stage, extra=None):
    """Fill a template. Returns (text, fact_keys) or (None, keys) if a fact is not applicable."""
    extra = extra or {}
    keys = KEY_RE.findall(tmpl)
    vals = {}
    fkeys = []
    for k in keys:
        if k in extra:
            vals[k] = extra[k]
        elif k in t["facts"]:
            v = fact_val(t, k, stage)
            if v is None:
                return None, [k]
            vals[k] = v
            fkeys.append(k)
        else:
            raise KeyError(f"{t['code']}: unknown placeholder {k} in {tmpl[:60]}")
    return tmpl.format(**vals), fkeys


def ctx(t):
    return dict(topic=t["name"], short=t["code"], md=t["md_title"])


def powers(t):
    if t["dept"] == "DPSS":
        return "Section 10(2) read with Section 18 of the Payment and Settlement Systems Act, 2007 (51 of 2007)"
    if t["code"] == "CIC":
        return "Section 11 of the Credit Information Companies (Regulation) Act, 2005 and Sections 21 and 35A of the Banking Regulation Act, 1949"
    if t["applies"] == ["NBFC"]:
        return "Sections 45JA, 45L and 45M of the Reserve Bank of India Act, 1934"
    return "Sections 21, 35A and 56 of the Banking Regulation Act, 1949 and Sections 45JA and 45L of the Reserve Bank of India Act, 1934"


def penal_law(t):
    if t["dept"] == "DPSS":
        return "Section 30 of the Payment and Settlement Systems Act, 2007"
    if t["applies"] == ["NBFC"]:
        return "Section 58G read with Section 58B(5)(aa) of the Reserve Bank of India Act, 1934"
    return ("Section 47A read with Section 46(4)(i) of the Banking Regulation Act, 1949, and Section 58G read with "
            "Section 58B(5)(aa) of the Reserve Bank of India Act, 1934, as applicable")


def pick(r, alts):
    return alts[r.randrange(len(alts))] if isinstance(alts, list) else alts


def cite(d):
    return f"{d['title']} dated {fmt_date(d['date'])} ({d['ref_no']})"

# ----------------------------------------------------------------- content blocks

class Doc:
    def __init__(self, d):
        self.d = d
        self.blocks = []
        self.fact_para = {}
        self.fact_section = {}

    def add(self, *b):
        self.blocks.append(b)

    def p(self, text, num=None):
        self.add("p", (f"{num} " if num else "") + text)

    def h1(self, text):
        self.add("h1", text)

    def h2(self, text):
        self.add("h2", text)

    def table(self, header, rows, widths=None):
        self.add("table", header, rows, widths)


def header_block(doc, t, d, kind_label=None):
    doc.add("rbihead", t["dept_name"])
    if kind_label:
        doc.add("kindlabel", kind_label)
    left = [d["ref_no"]] + ([d["dept_ref"]] if d["dept_ref"] else [])
    doc.add("refline", left, fmt_date(d["date"]))


def addressees(doc, t):
    doc.add("addr", t["addressees"])


def signature(doc, d, closing="Yours faithfully,"):
    doc.add("sig", closing, d["signatory"], d["designation"] + " (Synthetic)")


def topic_sections(doc, t, stage, start_no, r, record=True, sections=None):
    """Render topic sections as numbered paragraphs N, N.1, N.2 ... Returns next number."""
    n = start_no
    for title, paras in (sections or t["sections"]):
        doc.h2(f"{n}. {title}")
        k = 0
        for tmpl in paras:
            text, keys = fill(tmpl, t, stage)
            for key in keys:
                doc.fact_section.setdefault(key, n)
            if text is None:
                continue
            k += 1
            if record:
                for key in keys:
                    doc.fact_para.setdefault(key, f"{n}.{k}")
            doc.p(text, f"{n}.{k}")
        n += 1
    return n


def generic_chapter(doc, t, r, n, title, bank, extra=None):
    doc.h2(f"{n}. {title}")
    c = ctx(t)
    c.update(extra or {})
    for k, alts in enumerate(bank, 1):
        doc.p(pick(r, alts).format(**c), f"{n}.{k}")
    return n + 1


def old_circulars(t):
    r = rng_for("old-" + t["code"])
    out = []
    for i in range(r.randint(7, 13)):
        y = r.randint(2014, 2021)
        d = dt.date(y, r.randint(1, 12), r.randint(1, 28))
        f = fy(d)
        ref = f"{t['dept']}.{t['div']}.BC.SYN-{r.randint(10, 99)}/{t['file']}/{f}"
        subj = r.choice(G.OLD_SUBJECTS).format(topic=t["name"])
        out.append((ref, d, subj))
    out.sort(key=lambda x: x[1])
    return out


def related_text(t, d, docs):
    items = []
    for rc in t["related"]:
        cands = [x for x in docs if x["topic"] == rc and x["kind"] == "MD" and x["date"] <= d["date"]]
        if cands:
            items.append(cite(max(cands, key=lambda x: x["date"])))
    return items


def facts_table(doc, t, stage, fact_para):
    rows = []
    for key, f in t["facts"].items():
        v = fact_val(t, key, stage)
        if v is None:
            continue
        rows.append([f["label"][0].upper() + f["label"][1:], v, fact_para.get(key, "-")])
    doc.table(["Parameter", "Prescribed value", "Paragraph"], rows, [0.55, 0.3, 0.15])


def illustrations(doc, t, stage, r, n_cases):
    numeric = [(k, f) for k, f in t["facts"].items() if f["dir"] and f["values"][stage] is not None]
    rows = []
    for i in range(n_cases):
        k, f = numeric[i % len(numeric)]
        v = f["values"][stage]
        obs = v * r.choice([0.4, 0.5, 0.75, 0.9, 1.0, 1.1, 1.25, 1.5, 2.0])
        obs = round(obs, 1) if f["kind"] == "pct" else int(round(obs))
        if f["dir"] == "max":
            ok = obs <= v
            res = "Within the prescribed limit" if ok else "Exceeds the limit - non-compliant"
        else:
            ok = obs >= v
            res = "Meets the requirement" if ok else "Falls short - non-compliant"
        ent = f"RE-{chr(65 + i % 26)}"
        rows.append([str(i + 1), f"{ent}: {f['label']}", fmt(f["kind"], obs), fmt(f["kind"], v), res])
    doc.table(["Case", "Particulars", "Observed", "Prescribed", "Assessment"], rows, [0.07, 0.43, 0.15, 0.15, 0.2])


def form_annex(doc, t, title_prefix="Annex I"):
    fname, fields = t["form"]
    doc.add("pb")
    doc.h1(f"{title_prefix}: {fname}")
    doc.p("(To be submitted through the Central Information Management System. All amounts in Rupees unless otherwise stated.)")
    rows = [[str(i), f, fmtx, "Mandatory" if i <= 4 or i % 3 else "Mandatory where applicable"] for i, (f, fmtx) in enumerate(fields, 1)]
    doc.table(["S. No.", "Field", "Format", "Remarks"], rows, [0.08, 0.52, 0.18, 0.22])
    doc.h2("Instructions for filling the return")
    doc.p("1. Data shall be reported as on the last day of the reporting period and shall be reconciled with the books of accounts.")
    doc.p("2. Fields marked 'Mandatory where applicable' may be left blank only if the activity is not undertaken by the RE, and a nil statement shall be indicated in the remarks.")
    doc.p("3. The return shall be validated by the system before submission. Returns failing validation shall be treated as not submitted.")


def field_instructions(doc, t, r):
    doc.h2("Field-wise guidance")
    rules = ["Report the figure as on the last day of the reporting period.", "Report the cumulative figure for the reporting period.",
             "Report in absolute numbers without decimals.", "Report in Rs crore rounded to two decimal places.",
             "Use the code list published with the return; enter 'NA' where not applicable.", "Enter the date in DD-MM-YYYY format."]
    for i, (f, fmtx) in enumerate(t["form"][1], 1):
        rule = {"Number": rules[2], "Amount": rules[3], "Text": rules[4], "Code": rules[4]}.get(fmtx, rules[5] if "DD" in fmtx else rules[0])
        doc.p(f"Field {i} - {f}: {r.choice(rules[:2])} {rule} The system will reject the return if this field is inconsistent with the previous period without an explanation in the remarks column.")


def reporting_calendar(doc, d, r, freq="quarterly"):
    y = d["date"].year if d["date"].month >= 4 else d["date"].year - 1
    rows = []
    ends = [dt.date(y, 6, 30), dt.date(y, 9, 30), dt.date(y, 12, 31), dt.date(y + 1, 3, 31)]
    for i, e in enumerate(ends, 1):
        due = e + dt.timedelta(days=r.choice([15, 21, 30]))
        rows.append([f"Q{i} {y}-{str(y + 1)[2:]}", fmt_date(e), fmt_date(due), r.choice(["CIMS", "CIMS", "XBRL"])])
    doc.table(["Period", "Reporting date", "Due date", "Channel"], rows, [0.2, 0.3, 0.3, 0.2])


def narrative_illustrations(doc, t, stage, r):
    k = 0
    for key, f in t["facts"].items():
        v = f["values"][stage]
        if not f["dir"] or v is None:
            continue
        k += 1
        lo = v * r.choice([0.5, 0.8, 0.9]) if f["kind"] != "pct" else round(v * 0.8, 1)
        hi = v * r.choice([1.2, 1.5, 2.0]) if f["kind"] != "pct" else round(v * 1.2, 1)
        if f["kind"] != "pct":
            lo, hi = int(round(lo)), int(round(hi))
        good, bad = (lo, hi) if f["dir"] == "max" else (hi, lo)
        doc.p(f"Illustration {k}: The prescribed {f['label']} is {fmt(f['kind'], v)}. An RE where the observed position is {fmt(f['kind'], good)} complies with the requirement. "
              f"An RE where the observed position is {fmt(f['kind'], bad)} does not comply, and shall record the deviation, report it to its Board and rectify it before the next reporting date.")


def history_table(doc, t, docs, upto):
    rows = []
    sd = {}
    for x in docs:
        if x["topic"] == t["code"] and x["kind"] in ("MD", "AMEND", "NOTIF") and x["stage"] <= upto:
            sd[x["stage"]] = x
    for key, f in t["facts"].items():
        vals = []
        for s in sorted(sd):
            vals.append(fact_val(t, key, s) or "not prescribed")
        rows.append([f["label"][0].upper() + f["label"][1:]] + vals)
    hdr = ["Parameter"] + [f"{sd[s]['ref_no']} ({sd[s]['date'].year})" for s in sorted(sd)]
    w = 0.34
    doc.table(hdr, rows, [w] + [(1 - w) / len(sd)] * len(sd))


def consultation(doc, t, ch, a, b, r):
    doc.p("The draft amendments were placed on the Reserve Bank's website for public comments. The comments received are summarised below.")
    cats = ["Scheduled commercial banks", "Small finance banks", "Co-operative banks", "NBFCs", "Industry associations", "Individuals and others"]
    doc.table(["Category of respondent", "Number of responses"], [[c, str(r.randint(2, 40))] for c in cats], [0.7, 0.3])
    for key in ch:
        f = t["facts"][key]
        doc.p(r.choice(G.COMMENT_RESP).format(label=f["label"], old=fact_val(t, key, a) or "no specific provision", new=fact_val(t, key, b)))


def abbreviations(doc, t):
    ab = {}
    for term, _ in t["defs"] + G.GENERIC_DEFS:
        m = re.search(r"\(([A-Z][A-Za-z\-/]+)\)", term)
        if m:
            ab[m.group(1)] = term.split(" (")[0]
    ab.update({"CIMS": "Central Information Management System", "RE": "Regulated Entity", "KYC": "Know Your Customer",
               "NBFC": "Non-Banking Financial Company", "CRO": "Chief Risk Officer", "CCO": "Chief Compliance Officer"})
    doc.table(["Abbreviation", "Expansion"], [[k, v] for k, v in sorted(ab.items())], [0.3, 0.7])


# ----------------------------------------------------------------- document builders

def build_md(d, t, docs):
    doc = Doc(d)
    r = rng_for("md-" + d["doc_id"])
    st = d["stage"]
    header_block(doc, t, d, "MASTER DIRECTION")
    doc.add("title", d["title"])
    doc.p(pick(r, G.PREAMBLE).format(powers=powers(t)))
    doc.h1("Chapter I - Preliminary")
    doc.h2("1. Short Title and Commencement")
    doc.p(f"These Directions shall be called the Reserve Bank of India ({t['md_title']}), {d['date'].year}.", "1.1")
    doc.p(f"These Directions shall come into force with effect from {fmt_date(d['effective'])}.", "1.2")
    doc.h2("2. Applicability")
    doc.p("The provisions of these Directions shall apply to the following entities, hereinafter collectively referred to as Regulated Entities (REs):", "2.1")
    for i, a in enumerate(t["addressees"]):
        doc.p(f"({chr(97 + i)}) {a}")
    doc.p("These Directions shall not apply to Regional Rural Banks and Local Area Banks unless specifically stated otherwise.", "2.2")
    doc.h2("3. Definitions")
    doc.p("In these Directions, unless the context otherwise requires, the terms herein shall bear the meanings assigned to them below:", "3.1")
    defs = t["defs"] + G.GENERIC_DEFS
    for i, (term, df) in enumerate(defs):
        doc.p(f"({chr(97 + i)}) \"{term}\" means {df}")
    doc.p("All other expressions unless defined herein shall have the same meaning as have been assigned to them under the Banking Regulation Act, 1949, the Reserve Bank of India Act, 1934, or any statutory modification or re-enactment thereto.", "3.2")
    doc.h1("Chapter II - Board Approved Policy and Governance")
    n = generic_chapter(doc, t, r, 4, "Board Approved Policy", G.GOVERNANCE)
    doc.h1(f"Chapter III - {t['name']}: Regulatory Requirements")
    n = topic_sections(doc, t, st, n, r)
    doc.h1("Chapter IV - Key Regulatory Parameters")
    doc.h2(f"{n}. Summary of Prescribed Limits")
    doc.p("The key parameters prescribed under these Directions are summarised below for ready reference. In case of any inconsistency, the text of the relevant paragraph shall prevail.", f"{n}.1")
    facts_table(doc, t, st, doc.fact_para)
    n += 1
    doc.h1("Chapter V - Customer Protection, Controls and Reporting")
    n = generic_chapter(doc, t, r, n, "Customer Protection and Disclosures", G.CUSTOMER)
    n = generic_chapter(doc, t, r, n, "Internal Control, Audit and Compliance", G.CONTROL)
    doc.h1("Chapter VI - Risk Management, Technology and Records")
    n = generic_chapter(doc, t, r, n, "Risk Management", G.RISK)
    n = generic_chapter(doc, t, r, n, "Technology and Data Security", G.TECH)
    n = generic_chapter(doc, t, r, n, "Maintenance of Records", G.RECORDS)
    doc.h1("Chapter VII - Reporting, Supervision and Penal Provisions")
    doc.h2(f"{n}. Reporting Requirements")
    for k, s in enumerate(G.REPORTING, 1):
        doc.p(s.format(form_name=t["form"][0].split(":")[0], days=r.choice([15, 21, 30])), f"{n}.{k}")
    n += 1
    doc.h2(f"{n}. Penal Provisions")
    for k, s in enumerate(G.PENAL, 1):
        doc.p(s.format(penal_law=penal_law(t)), f"{n}.{k}")
    n += 1
    doc.h2(f"{n}. Supervisory Review, Exemptions and Interpretation")
    for k, sx in enumerate(G.SUPERVISION, 1):
        doc.p(sx, f"{n}.{k}")
    n += 1
    if st == 2:
        doc.h2(f"{n}. Transitional Arrangements")
        for k, sx in enumerate(G.TRANSITION, 1):
            doc.p(sx, f"{n}.{k}")
        n += 1
    rel = related_text(t, d, docs)
    if rel:
        doc.h2(f"{n}. Related Instructions")
        doc.p("REs shall also comply with the following related instructions, as amended from time to time:", f"{n}.1")
        for i, x in enumerate(rel):
            doc.p(f"({chr(97 + i)}) {x}")
        n += 1
    doc.h1("Chapter VIII - Repeal and Saving")
    doc.h2(f"{n}. Repeal of Instructions")
    olds = old_circulars(t)
    if st == 0:
        doc.p("With the issue of these Directions, the instructions contained in the circulars listed in the Appendix stand repealed.", f"{n}.1")
    else:
        sup = [x for x in docs if x["doc_id"] in d["supersedes"]]
        doc.p("With the issue of these Directions, the following instructions stand repealed, along with the circulars listed in the Appendix to the earlier Master Direction:", f"{n}.1")
        for i, x in enumerate(sup):
            doc.p(f"({chr(97 + i)}) {cite(x)}")
        doc.p("The Frequently Asked Questions issued with reference to the repealed instructions stand withdrawn. Revised FAQs, where necessary, will be issued separately.", f"{n}.2")
    doc.p("Notwithstanding such repeal, any action taken or purported to have been taken, or initiated, under the repealed instructions shall continue to be governed by the provisions thereof.", f"{n}.{2 if st == 0 else 3}")
    doc.p("All approvals or acknowledgements granted under the repealed instructions shall be deemed to have been granted under these Directions.", f"{n}.{3 if st == 0 else 4}")
    signature(doc, d, "")
    form_annex(doc, t)
    field_instructions(doc, t, r)
    doc.h2("Reporting calendar")
    reporting_calendar(doc, d, r)
    doc.add("pb")
    doc.h1("Annex II: Illustrative Examples")
    narrative_illustrations(doc, t, st, r)
    doc.p("The following hypothetical cases illustrate the application of the prescribed limits. The entities referred to are illustrative and the figures do not relate to any actual RE.")
    illustrations(doc, t, st, r, r.randint(14, 24))
    doc.p("Note: Where an RE is found to be non-compliant, it shall rectify the position immediately and report the deviation to its Board in the next meeting, along with the reasons and the steps taken to prevent recurrence.")
    doc.h1("Annex III: Checklist for the Board Approved Policy")
    items = [f"Policy covers {s[0].lower()}" for s in t["sections"]] + [
        "Roles of Board, committees and senior management defined", "Escalation matrix for non-compliance specified",
        "Training plan for staff approved", "Disclosure of charges and terms to customers", "Consent management process documented",
        "Internal audit coverage of these Directions", "Compliance testing programme", "Record keeping and retrieval",
        "Outsourcing arrangements reviewed", "Reporting calendar and responsibility", "Annual review of the policy scheduled"]
    doc.table(["S. No.", "Item", "Complied (Yes/No)", "Remarks"], [[str(i), it, "", ""] for i, it in enumerate(items, 1)], [0.08, 0.57, 0.17, 0.18])
    doc.h1("Annex IV: Abbreviations")
    abbreviations(doc, t)
    if st == 2:
        doc.add("pb")
        doc.h1("Annex V: Evolution of Key Parameters")
        doc.p("The table below shows how the key parameters have changed across the instructions consolidated in these Directions. Values in the last column are those prescribed by these Directions.")
        history_table(doc, t, docs, 2)
        doc.h2("Summary of changes from the earlier instructions")
        for key in changed_facts(t, 1, 2):
            f = t["facts"][key]
            doc.p(f"- The {f['label']} has been revised from {fact_val(t, key, 1) or 'no specific provision'} to {fact_val(t, key, 2)}.")
    doc.h1("Appendix: List of Circulars Consolidated" + (" and Repealed" if st == 0 else " in the Earlier Master Direction"))
    rows = [[str(i), ref, fmt_date(dd), subj] for i, (ref, dd, subj) in enumerate(olds, 1)]
    doc.table(["S. No.", "Circular No.", "Date", "Subject"], rows, [0.07, 0.38, 0.17, 0.38])
    return doc


def changed_facts(t, a, b):
    out = []
    for key, f in t["facts"].items():
        if f["values"][a] != f["values"][b]:
            out.append(key)
    return out


def build_amend(d, t, docs, built):
    doc = Doc(d)
    r = rng_for("am-" + d["doc_id"])
    parent = next(x for x in docs if x["doc_id"] == d["parent"])
    pdoc = built[parent["doc_id"]]
    st, pst = d["stage"], d["parent_stage"]
    notif = d["kind"] == "NOTIF"
    header_block(doc, t, d, "NOTIFICATION" if notif else None)
    if not notif:
        addressees(doc, t)
        doc.p("Madam / Dear Sir,")
    doc.add("title", d["title"])
    if notif:
        doc.p(f"The Reserve Bank of India, having considered it necessary in the public interest, and being satisfied that for the purpose of enabling the Bank to regulate the credit system of the country to its advantage, it is necessary to amend the {cite(parent)} (hereinafter referred to as 'the Directions'), in exercise of the powers conferred by {powers(t)}, hereby directs that the Directions shall be amended with effect from {fmt_date(d['effective'])} as specified below.")
    else:
        doc.p(f"Please refer to the {cite(parent)} (hereinafter referred to as 'the Directions'), which laid down the regulatory framework for {t['name'].lower()}.", "1.")
        doc.p(pick(r, G.AMEND_WHY), "2.")
    ch = changed_facts(t, pst, st)
    n = 3
    doc.h2(f"{n}. Amendments to the Directions")
    rows = []
    k = 0
    for key in ch:
        f = t["facts"][key]
        old, new = fact_val(t, key, pst), fact_val(t, key, st)
        k += 1
        if old is None:
            sec = pdoc.fact_section.get(key, "-")
            doc.p(f"In paragraph {sec} of the Directions, a new sub-paragraph shall be inserted at the end prescribing the {f['label']} as {new}.", f"{n}.{k}")
            rows.append([f"{sec} (new)", "No provision", f"{f['label'][0].upper() + f['label'][1:]}: {new}"])
        else:
            p = pdoc.fact_para.get(key, pdoc.fact_section.get(key, "-"))
            doc.p(f"In paragraph {p} of the Directions, the {f['label']} of {old} shall be substituted by {new}.", f"{n}.{k}")
            rows.append([str(p), f"{f['label'][0].upper() + f['label'][1:]}: {old}", new])
        doc.fact_para.setdefault(key, f"{n}.{k}")
    doc.p(f"The amendments are summarised in the table below.", f"{n}.{k + 1}")
    doc.table(["Paragraph of the Directions", "Existing provision", "Amended provision"], rows, [0.2, 0.45, 0.35])
    n += 1
    doc.h2(f"{n}. Consultation")
    consultation(doc, t, ch, pst, st, r)
    n += 1
    if d["topic"] == "DL" and st == 3:
        doc.h2(f"{n}. Additional Requirements")
        extra = [
            "The KFS shall now also state the Annual Percentage Rate inclusive of all fees, the name of every LSP involved, and the grievance redressal officer's contact details.",
            "Flagged transactions shall be reviewed by an officer not below the rank of Scale III. Reasons for closing an alert without action shall be recorded in the system.",
            "REs shall submit a quarterly return on digital loans in Form DL-Q (Annex I) through the CIMS portal within 15 days from the end of each quarter, beginning with the quarter ending June 30, 2027.",
            "The transaction monitoring thresholds in these amendments shall apply to all borrower accounts linked to digital loans, whether the loan is sourced through the RE's own DLA or through an LSP.",
        ]
        for i, s in enumerate(extra, 1):
            doc.p(s, f"{n}.{i}")
        n += 1
    doc.h2(f"{n}. Revised Text of the Amended Paragraphs")
    doc.p("For ease of reference, the text of the paragraphs as amended is reproduced below:", f"{n}.1")
    shown = set()
    for title, paras in t["sections"]:
        for tmpl in paras:
            text, keys = fill(tmpl, t, st)
            if text and any(k2 in ch for k2 in keys) and text not in shown:
                shown.add(text)
                key0 = [k2 for k2 in keys if k2 in ch][0]
                doc.p(f"[{title}] {text}", f"(para {pdoc.fact_para.get(key0, pdoc.fact_section.get(key0, '-'))})")
    n += 1
    doc.h2(f"{n}. Effective Date and Transitional Arrangements")
    doc.p(f"These amendments shall come into force with effect from {fmt_date(d['effective'])}.", f"{n}.1")
    if d["effective"] > d["date"]:
        doc.p(f"Until {fmt_date(d['effective'])}, the existing provisions of the Directions shall continue to apply.", f"{n}.2")
    else:
        doc.p("The amendments shall apply to all new and existing arrangements from the effective date.", f"{n}.2")
    for i, s in enumerate(r.sample(G.TRANSITION, 2), 3):
        doc.p(s, f"{n}.{i}")
    n += 1
    doc.h2(f"{n}. Other Provisions")
    doc.p("All other provisions of the Directions shall remain unchanged.", f"{n}.1")
    if st == 1:
        doc.p("An updated Master Direction incorporating these amendments will be issued in due course.", f"{n}.2")
    signature(doc, d, "" if notif else "Yours faithfully,")
    if d["topic"] == "DL" and st == 3:
        form_annex(doc, t)
    else:
        doc.add("pb")
        doc.h1("Annex I: Implementation Checklist")
        acts = ["Board approval of revised policy", "Changes to core systems and applications", "Revision of customer-facing documents",
                "Training of staff in affected functions", "Communication to existing customers", "Testing and sign-off by compliance",
                "Update of reporting templates", "Internal audit review of implementation"]
        rows = []
        for i, a in enumerate(acts, 1):
            due = d["effective"] - dt.timedelta(days=max(0, 10 * (len(acts) - i)))
            if due < d["date"]:
                due = d["date"] + dt.timedelta(days=7 * i)
            rows.append([str(i), a, fmt_date(due), r.choice(["Compliance", "Operations", "IT", "Risk", "Business"])])
        doc.table(["S. No.", "Action", "Target date", "Owner"], rows, [0.08, 0.5, 0.22, 0.2])
        doc.h1("Annex II: Illustrations under the Amended Provisions")
        narrative_illustrations(doc, t, st, r)
        illustrations(doc, t, st, r, r.randint(8, 14))
    doc.h1("Annex III: Position of Key Parameters after these Amendments")
    history_table(doc, t, docs, st)
    return doc


def build_circ(d, t, docs, built):
    doc = Doc(d)
    r = rng_for("circ-" + d["doc_id"])
    md1 = find(docs, t["code"], "MD", stage=0)
    am1 = [x for x in docs if x["topic"] == t["code"] and x["kind"] in ("AMEND", "NOTIF") and x["stage"] == 1][0]
    header_block(doc, t, d)
    addressees(doc, t)
    doc.p("Madam / Dear Sir,")
    doc.add("title", d["title"])
    doc.p(f"Please refer to the {cite(md1)}, as amended by {cite(am1)}.", "1.")
    doc.p(pick(r, G.CIRC_OBS).format(section=d["circ_section"].lower()), "2.")
    doc.p("Accordingly, REs are advised to comply with the following instructions:", "3.")
    secs = [s for s in t["sections"] if s[0] == d["circ_section"]]
    others = [s for s in t["sections"] if s[0] != d["circ_section"]]
    secs.append(others[r.randrange(len(others))])
    n = topic_sections(doc, t, d["stage"], 4, r, sections=secs)
    doc.h2(f"{n}. Implementation Timelines")
    doc.p("REs shall implement the above instructions as per the following timelines:", f"{n}.1")
    rows = []
    for i, m in enumerate(["Gap assessment against these instructions", "Board approval of revised procedures", "System changes and testing", "Full implementation"], 1):
        rows.append([str(i), m, fmt_date(d["date"] + dt.timedelta(days=r.randint(20, 35) * i))])
    doc.table(["S. No.", "Milestone", "Timeline"], rows, [0.1, 0.6, 0.3])
    n += 1
    if r.random() < 0.6:
        n = generic_chapter(doc, t, r, n, "Controls and Monitoring", G.CONTROL)
    if r.random() < 0.5:
        n = generic_chapter(doc, t, r, n, "Technology Requirements", G.TECH)
    doc.h2(f"{n}. Reporting")
    doc.p(f"REs shall report the status of implementation in {t['form'][0]} at Annex I for the first reporting period after the full implementation date, along with the regular return.", f"{n}.1")
    doc.p("The compliance function shall certify the implementation and the certificate shall be retained on record for verification during supervisory examination.", f"{n}.2")
    n += 1
    doc.h2(f"{n}. Applicability")
    doc.p(f"These instructions shall come into force with effect from {fmt_date(d['effective'])} and shall be read with the Directions referred to in paragraph 1.", f"{n}.1")
    signature(doc, d)
    form_annex(doc, t)
    doc.h1("Annex II: Illustrative Compliance Checks")
    narrative_illustrations(doc, t, d["stage"], r)
    illustrations(doc, t, d["stage"], r, r.randint(6, 10))
    return doc


def build_faq(d, t, docs, built):
    doc = Doc(d)
    r = rng_for("faq-" + d["doc_id"])
    st = d["stage"]
    md = max([x for x in docs if x["topic"] == t["code"] and x["kind"] == "MD" and x["date"] <= d["date"]], key=lambda x: x["date"])
    mdoc = built[md["doc_id"]]
    ams = [x for x in docs if x["topic"] == t["code"] and x["kind"] in ("AMEND", "NOTIF") and md["date"] <= x["date"] <= d["date"]]
    doc.add("rbihead", t["dept_name"])
    doc.add("kindlabel", "FREQUENTLY ASKED QUESTIONS")
    doc.add("refline", [d["ref_no"]], f"Updated as on {fmt_date(d['date'])}")
    doc.add("title", d["title"])
    intro = f"These FAQs relate to the {cite(md)}"
    if ams:
        intro += ", as amended by " + "; ".join(cite(a) for a in ams)
    doc.p(intro + ". The FAQs are intended to clarify the provisions and do not modify them. In case of any inconsistency, the Directions shall prevail.")
    if d["supersedes"]:
        old = next(x for x in docs if x["doc_id"] == d["supersedes"][0])
        doc.p(f"These FAQs replace the FAQs issued on {fmt_date(old['date'])} ({old['ref_no']}), which stand withdrawn.")
    for a in ams:
        if a["effective"] > d["date"]:
            doc.p(f"Note: The amendments issued on {fmt_date(a['date'])} come into force on {fmt_date(a['effective'])}. Answers below reflect the provisions in force as on the date of these FAQs.")
    qn = 0
    eff_stage = st
    for a in ams:
        if a["effective"] > d["date"]:
            eff_stage = min(eff_stage, a["parent_stage"])

    def qa(q, a):
        nonlocal qn
        qn += 1
        doc.add("q", f"Q{qn}. {q}")
        doc.p(f"Answer: {a}")

    doc.h1("A. General")
    for q, a in r.sample(G.GENERIC_FAQ, 3):
        qa(q, a)
    for term, df in t["defs"]:
        qa(f"What is meant by '{term}'?", f"'{term}' means {df}")
    doc.h1(f"B. {t['name']}")
    for q, a in t["faq"]:
        text, keys = fill(a, t, eff_stage)
        if text is None:
            continue
        paras = sorted({mdoc.fact_para.get(k, "") for k in keys} - {""})
        if paras:
            text += f" (Paragraph {', '.join(paras)} of the Master Direction.)"
        qa(q, text)
    for title, paras in t["sections"]:
        texts = [fill(x, t, eff_stage)[0] for x in paras]
        texts = [x for x in texts if x]
        if texts:
            qa(f"What do the Directions require on {title.lower()}?", " ".join(texts[:2]))
    doc.h1("C. Prescribed Limits and Timelines")
    for key, f in t["facts"].items():
        v = fact_val(t, key, eff_stage)
        if v is None:
            continue
        p = mdoc.fact_para.get(key)
        src = f" This is specified in paragraph {p} of the Master Direction." if p else ""
        qa(f"What is the {f['label']}?", f"The {f['label']} is {v}.{src}")
    if ams:
        a0 = ams[-1]
        ch = changed_facts(t, a0["parent_stage"], a0["stage"])
        qa(f"What changed with the amendment issued on {fmt_date(a0['date'])}?", " ".join(
            f"The {t['facts'][k]['label']} changed from {fact_val(t, k, a0['parent_stage']) or 'no provision'} to {fact_val(t, k, a0['stage'])}." for k in ch)
            + f" The amendment is effective from {fmt_date(a0['effective'])}.")
    doc.h1("D. Reporting and Implementation")
    qa(f"What is to be reported in {t['form'][0].split(':')[0]}?", "The return covers: " + "; ".join(f for f, _ in t["form"][1]) + ".")
    rest = [x for x in G.GENERIC_FAQ if x not in []] + G.MORE_FAQ
    for q, a in r.sample(rest, r.randint(6, 10)):
        qa(q, a)
    qa("Where can the full text of the Directions be found?", f"The full text is in the {cite(md)}. The Directions, amendments and these FAQs are available with the issuing department.")
    doc.add("sig", "", t["dept_name"] + " (Synthetic)", "")
    return doc


def build_mc(d, t, docs, built):
    doc = Doc(d)
    r = rng_for("mc-" + d["doc_id"])
    header_block(doc, t, d, "MASTER CIRCULAR")
    addressees(doc, t)
    doc.p("Madam / Dear Sir,")
    doc.add("title", d["title"])
    yr = d["date"].year
    doc.p(f"The Reserve Bank of India has, from time to time, issued a number of guidelines and instructions on {t['name'].lower()}. This Master Circular consolidates the instructions on the subject issued up to June 30, {yr}, as listed in the Appendix.", "1.")
    if d["supersedes"]:
        old = next(x for x in docs if x["doc_id"] == d["supersedes"][0])
        doc.p(f"This Master Circular supersedes the {cite(old)}.", "2.")
    else:
        doc.p("This Master Circular has been placed on the Reserve Bank's website for reference.", "2.")
    signature(doc, d)
    doc.add("pb")
    doc.h1("A. Purpose")
    doc.p(f"To provide a framework of rules, regulations and instructions to be followed by REs with respect to {t['name'].lower()}.")
    doc.h1("B. Classification")
    doc.p("A statutory guideline issued by the Reserve Bank in exercise of the powers conferred by the statutes listed in the instructions consolidated.")
    doc.h1("C. Scope of Application")
    for i, a in enumerate(t["addressees"]):
        doc.p(f"({chr(97 + i)}) {a}")
    doc.h1("D. Structure")
    n = generic_chapter(doc, t, r, 1, "Policy and Governance", G.GOVERNANCE)
    n = topic_sections(doc, t, d["stage"], n, r)
    n = generic_chapter(doc, t, r, n, "Customer Protection", G.CUSTOMER)
    n = generic_chapter(doc, t, r, n, "Internal Control", G.CONTROL)
    n = generic_chapter(doc, t, r, n, "Risk Management", G.RISK)
    n = generic_chapter(doc, t, r, n, "Technology and Data Security", G.TECH)
    n = generic_chapter(doc, t, r, n, "Maintenance of Records", G.RECORDS)
    doc.h2(f"{n}. Summary of Limits")
    facts_table(doc, t, d["stage"], doc.fact_para)
    n += 1
    doc.h2(f"{n}. Penal Provisions")
    for k, sx in enumerate(G.PENAL, 1):
        doc.p(sx.format(penal_law=penal_law(t)), f"{n}.{k}")
    form_annex(doc, t)
    field_instructions(doc, t, r)
    doc.add("pb")
    doc.h1("Annex II: Illustrations")
    narrative_illustrations(doc, t, d["stage"], r)
    illustrations(doc, t, d["stage"], r, r.randint(10, 16))
    doc.add("pb")
    doc.h1("Appendix: List of Circulars Consolidated in this Master Circular")
    cons = [x for x in docs if x["topic"] == t["code"] and x["kind"] in ("MD", "AMEND", "NOTIF", "CIRC") and x["date"] <= dt.date(yr, 6, 30)]
    rows = [[str(i), ref, fmt_date(dd), subj] for i, (ref, dd, subj) in enumerate(old_circulars(t), 1)]
    for x in cons:
        rows.append([str(len(rows) + 1), x["ref_no"], fmt_date(x["date"]), x["title"]])
    doc.table(["S. No.", "Circular No.", "Date", "Subject"], rows, [0.07, 0.3, 0.17, 0.46])
    return doc


def build_draft(d, t, docs, built):
    doc = Doc(d)
    r = rng_for("dr-" + d["doc_id"])
    md2 = find(docs, t["code"], "MD", stage=2)
    am2 = [x for x in docs if x["topic"] == t["code"] and x["kind"] == "AMEND" and x["stage"] == 3]
    cur_stage = 3 if (am2 and am2[0]["date"] <= d["date"]) else 2
    header_block(doc, t, d, "DRAFT FOR PUBLIC COMMENTS")
    doc.add("title", d["title"])
    doc.p(f"The Reserve Bank has today placed on its website the draft amendments to the {cite(md2)} for public comments. Comments and feedback may be submitted by {fmt_date(d['comments_by'])} through the link provided on the Reserve Bank's website, or by email with the subject line 'Comments on draft {t['code']} amendments'.", "1.")
    doc.p("These draft Directions are released for public consultation only. They are not in force and shall not be acted upon. Until final Directions are issued, the existing instructions shall continue to apply.", "2.")
    if am2 and am2[0]["date"] <= d["date"]:
        doc.p(f"The existing instructions include the amendments issued vide {cite(am2[0])}, effective from {fmt_date(am2[0]['effective'])}.", "3.")
    doc.h1("Summary of Proposed Changes")
    ch = changed_facts(t, cur_stage, 4)
    rows = [[t["facts"][k]["label"][0].upper() + t["facts"][k]["label"][1:], fact_val(t, k, cur_stage) or "No provision", fact_val(t, k, 4)] for k in ch]
    doc.table(["Parameter", "Existing (in force)", "Proposed"], rows, [0.5, 0.25, 0.25])
    doc.h1("Draft Text")
    n = generic_chapter(doc, t, r, 1, "Board Approved Policy", G.GOVERNANCE)
    n = topic_sections(doc, t, 4, n, r)
    n = generic_chapter(doc, t, r, n, "Customer Protection and Disclosures", G.CUSTOMER)
    n = generic_chapter(doc, t, r, n, "Internal Control, Audit and Compliance", G.CONTROL)
    n = generic_chapter(doc, t, r, n, "Risk Management", G.RISK)
    doc.h2(f"{n}. Proposed Limits")
    facts_table(doc, t, 4, doc.fact_para)
    doc.add("pb")
    doc.h1("Annex I: History of the Parameters under Review")
    history_table(doc, t, docs, 3)
    doc.h1("Annex II: Illustrations under the Proposed Provisions")
    narrative_illustrations(doc, t, 4, r)
    illustrations(doc, t, 4, r, r.randint(8, 12))
    doc.h1("Annex III: Questions for Consultation")
    for i, k in enumerate(ch, 1):
        f = t["facts"][k]
        doc.p(f"Q{i}. Is the proposed {f['label']} of {fact_val(t, k, 4)} appropriate? Respondents may provide data on the likely impact on operations and customers, and suggest alternatives with reasons.")
    doc.p(f"Q{len(ch) + 1}. What implementation timeline would be reasonable for the proposed changes? Please indicate the systems and processes that would need modification.")
    doc.p(f"Q{len(ch) + 2}. Are there any other aspects of the framework on {t['name'].lower()} that require review?")
    doc.add("sig", "", d["signatory"], d["designation"] + " (Synthetic)")
    return doc


def build_pr(d, t, docs, built):
    doc = Doc(d)
    r = rng_for("pr-" + d["doc_id"])
    doc.add("rbihead", "Department of Communication")
    doc.add("kindlabel", "PRESS RELEASE")
    doc.add("refline", [d["ref_no"]], fmt_date(d["date"]))
    doc.add("title", d["title"])
    md2 = find(docs, t["code"], "MD", stage=2)
    pk = d["pr_kind"]
    if pk == "launch":
        md1 = find(docs, t["code"], "MD", stage=0)
        doc.p(f"The Reserve Bank of India has today issued the {cite(md2)}. The Directions consolidate and update the instructions on {t['name'].lower()} issued since the {cite(md1)}.")
        doc.p(f"The Directions will come into force from {fmt_date(md2['effective'])} and repeal {len(md2['supersedes'])} instructions issued earlier, besides the older circulars listed in the Appendix to the earlier Master Direction.")
        doc.h2("Key changes")
        ch = changed_facts(t, 1, 2)
        rows = [[t["facts"][k]["label"][0].upper() + t["facts"][k]["label"][1:], fact_val(t, k, 1) or "No provision", fact_val(t, k, 2)] for k in ch]
        if rows:
            doc.table(["Parameter", "Earlier", "Revised"], rows, [0.5, 0.25, 0.25])
        else:
            doc.p("The prescribed limits remain unchanged; the Directions bring all instructions together in one place.")
        doc.h2("Main features of the Directions")
        for title, paras in t["sections"]:
            text, _ = fill(paras[0], t, 2)
            if text:
                doc.p(f"- {title}: {text}")
        doc.p("The Reserve Bank had placed the draft Directions for public comments. The final Directions have been issued after taking into account the comments received.")
        doc.h2("Key parameters under the Directions")
        facts_table(doc, t, 2, built[md2["doc_id"]].fact_para)
        doc.h2("Background")
        doc.p(f"The instructions on {t['name'].lower()} were first consolidated in a Master Direction in {find(docs, t['code'], 'MD', stage=0)['date'].year}, and were subsequently amended and supplemented by circulars. The new Directions bring these instructions together, incorporate the amendments and revise certain limits in light of experience.")
    elif pk == "penalty":
        ten = next(x for x in TENANTS if x["code"] == d["tenant"])
        amt = r.choice([2.5, 3, 5, 7.5, 10, 12.5, 15, 21, 25, 32.3, 40])
        order = d["date"] - dt.timedelta(days=r.randint(3, 12))
        mdoc = built[md2["doc_id"]]
        doc.p(f"The Reserve Bank of India (RBI) has, by an order dated {fmt_date(order)}, imposed a monetary penalty of Rs {num(amt)} lakh on {ten['legal_name']}, {ten['city']} (the entity) for non-compliance with certain directions issued by RBI on '{md2['title']}' ({md2['ref_no']}). This penalty has been imposed in exercise of powers conferred on RBI under {penal_law(t)}.")
        insp_year = 2026 if d["date"] > dt.date(2026, 7, 31) else 2025
        doc.p(f"A statutory inspection of the entity was conducted by RBI with reference to its financial position as on March 31, {insp_year}. Based on supervisory findings of non-compliance with RBI directions and related correspondence, a notice was issued to the entity advising it to show cause why a penalty should not be imposed on it for its failure to comply with the said directions.")
        doc.p("After considering the entity's reply to the notice, additional submissions made by it and oral submissions made during the personal hearing, RBI found, inter alia, that the following charges against the entity were sustained, warranting imposition of monetary penalty. The entity had:")
        keys = [k for k in t["facts"] if fact_val(t, k, 2) and t["facts"][k]["dir"]]
        chosen = r.sample(keys, min(3, len(keys)))
        rows = []
        for i, k in enumerate(chosen, 1):
            f = t["facts"][k]
            doc.p(f"({chr(96 + i)}) failed to comply with the requirement relating to the {f['label']}, prescribed as {fact_val(t, k, 2)} under paragraph {mdoc.fact_para.get(k, mdoc.fact_section.get(k, '-'))} of the Directions;")
            rows.append([str(i), f["label"][0].upper() + f["label"][1:], str(mdoc.fact_para.get(k, "-")), r.choice(["Sustained", "Sustained", "Partly sustained"])])
        doc.p("This action is based on deficiencies in regulatory compliance and is not intended to pronounce upon the validity of any transaction or agreement entered into by the entity with its customers. Further, imposition of this monetary penalty is without prejudice to any other action that may be initiated by RBI against the entity.")
        doc.h2("Summary of charges")
        doc.table(["S. No.", "Requirement", "Paragraph of the Directions", "Finding"], rows, [0.08, 0.52, 0.2, 0.2])
        doc.h2("About the Directions")
        for title, paras in t["sections"][:3]:
            text, _ = fill(paras[0], t, 2)
            if text:
                doc.p(f"- {title}: {text}")
        doc.h2("Details of the regulatory process")
        doc.table(["Stage", "Date"], [["Reference date of inspection", f"March 31, {insp_year}"], ["Show cause notice issued", fmt_date(order - dt.timedelta(days=r.randint(60, 120)))],
                                      ["Personal hearing", fmt_date(order - dt.timedelta(days=r.randint(10, 40)))], ["Order imposing penalty", fmt_date(order)]], [0.6, 0.4])
    else:
        doc.p(f"The Reserve Bank of India today released data on {t['name'].lower()} for the period ended {d['date'].strftime('%B %Y')}. The data are compiled from the returns submitted by REs in {t['form'][0]}.")
        metrics = [f for f, k in t["form"][1] if k in ("Number", "Amount")][:6]
        months = []
        y, m = d["date"].year, d["date"].month
        for i in range(r.randint(9, 12)):
            months.insert(0, dt.date(y, m, 1))
            m -= 1
            if m == 0:
                y, m = y - 1, 12
        rows = []
        base = {mt: r.randint(800, 90000) for mt in metrics}
        for mo in months:
            row = [mo.strftime("%b %Y")]
            for mt in metrics[:4]:
                base[mt] = int(base[mt] * r.uniform(0.97, 1.08))
                row.append(inr(base[mt]))
            rows.append(row)
        doc.h2("Table 1: Monthly trend")
        doc.table(["Month"] + [mt[:38] for mt in metrics[:4]], rows, [0.16] + [0.21] * 4)
        doc.h2("Table 2: Distribution by type of RE (latest month)")
        rows2 = []
        for rt in ["Public sector banks", "Private sector banks", "Small finance banks", "Payments banks", "Urban co-operative banks", "NBFCs"]:
            rows2.append([rt] + [inr(r.randint(50, 40000)) for _ in metrics[:3]])
        doc.table(["Type of RE"] + [mt[:38] for mt in metrics[:3]], rows2, [0.31] + [0.23] * 3)
        doc.h2("Table 3: State-wise distribution (latest month, share in per cent)")
        states = ["Maharashtra", "Karnataka", "Tamil Nadu", "Uttar Pradesh", "Gujarat", "Telangana", "West Bengal", "Rajasthan", "Delhi", "Others"]
        shares = [r.uniform(3, 18) for _ in states]
        tot = sum(shares)
        doc.table(["State", "Share (per cent)"], [[s2, f"{100 * x / tot:.1f}"] for s2, x in zip(states, shares)], [0.6, 0.4])
        doc.h2("Highlights")
        for mt in metrics[:3]:
            doc.p(f"- {mt} grew by {r.uniform(2, 28):.1f} per cent over the corresponding month of the previous year.")
        doc.p("Note: Data are provisional and based on returns received from REs. Figures may not add up due to rounding.")
        doc.h2("Methodology")
        doc.p(f"The statistics are compiled from returns submitted in {t['form'][0]} under the {cite(md2) if md2['date'] <= d['date'] else cite(find(docs, t['code'], 'MD', stage=0))}. Data for the latest month are provisional and subject to revision in the next release. State-wise shares are based on the location of the reporting office.")
    doc.add("sig", "", r.choice(["Puneet Arora-Shenoy", "Kavya Ramaswamy", "Ishaan Varadkar"]), "Chief General Manager, Department of Communication (Synthetic)")
    return doc


BUILDERS = dict(MD=build_md, AMEND=build_amend, NOTIF=build_amend, CIRC=build_circ, FAQ=build_faq, MC=build_mc,
                DRAFT=build_draft, PR=build_pr)

# ----------------------------------------------------------------- rendering

ST = dict(
    body=ParagraphStyle("body", fontName="Times-Roman", fontSize=10.5, leading=14, alignment=TA_JUSTIFY, spaceAfter=5),
    h1=ParagraphStyle("h1", fontName="Times-Bold", fontSize=12, leading=15, alignment=TA_CENTER, spaceBefore=10, spaceAfter=6),
    h2=ParagraphStyle("h2", fontName="Times-Bold", fontSize=10.5, leading=14, spaceBefore=7, spaceAfter=3),
    q=ParagraphStyle("q", fontName="Times-Bold", fontSize=10.5, leading=14, spaceBefore=6, spaceAfter=2),
    title=ParagraphStyle("title", fontName="Times-Bold", fontSize=11.5, leading=15, spaceBefore=8, spaceAfter=10),
    head1=ParagraphStyle("head1", fontName="Times-Bold", fontSize=14, leading=17, alignment=TA_CENTER),
    head2=ParagraphStyle("head2", fontName="Times-Roman", fontSize=10.5, leading=13, alignment=TA_CENTER),
    kind=ParagraphStyle("kind", fontName="Times-Bold", fontSize=11, leading=14, alignment=TA_CENTER, spaceBefore=6),
    ref=ParagraphStyle("ref", fontName="Times-Roman", fontSize=10, leading=13),
    cell=ParagraphStyle("cell", fontName="Times-Roman", fontSize=9, leading=11),
    cellb=ParagraphStyle("cellb", fontName="Times-Bold", fontSize=9, leading=11),
    addr=ParagraphStyle("addr", fontName="Times-Roman", fontSize=10.5, leading=13),
)
WIDTH = A4[0] - 40 * mm


def render(doc, path):
    d = doc.d
    story = []
    for b in doc.blocks:
        k = b[0]
        if k == "rbihead":
            story += [Paragraph("RESERVE BANK OF INDIA (SYNTHETIC)", ST["head1"]), Paragraph(escape(b[1]), ST["head2"]),
                      Paragraph("Central Office, Mumbai - 400 001", ST["head2"]), Spacer(1, 6)]
        elif k == "kindlabel":
            story.append(Paragraph(escape(b[1]), ST["kind"]))
        elif k == "refline":
            left = "<br/>".join(escape(x) for x in b[1])
            t = Table([[Paragraph(left, ST["ref"]), Paragraph(escape(b[2]), ParagraphStyle("r", parent=ST["ref"], alignment=2))]],
                      colWidths=[WIDTH * 0.7, WIDTH * 0.3])
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
            story += [Spacer(1, 8), t, Spacer(1, 8)]
        elif k == "addr":
            story.append(Paragraph("<br/>".join(escape(x) for x in b[1]), ST["addr"]))
            story.append(Spacer(1, 6))
        elif k == "title":
            story.append(Paragraph(escape(b[1]), ST["title"]))
        elif k == "h1":
            story.append(Paragraph(escape(b[1]), ST["h1"]))
        elif k == "h2":
            story.append(Paragraph(escape(b[1]), ST["h2"]))
        elif k == "q":
            story.append(Paragraph(escape(b[1]), ST["q"]))
        elif k == "p":
            story.append(Paragraph(escape(b[1]), ST["body"]))
        elif k == "pb":
            story.append(PageBreak())
        elif k == "sig":
            parts = [Spacer(1, 10)]
            if b[1]:
                parts.append(Paragraph(escape(b[1]), ST["body"]))
            parts += [Spacer(1, 18), Paragraph(f"({escape(b[2])})" if b[2] else "", ST["body"]),
                      Paragraph(escape(b[3]), ST["body"])]
            story.append(KeepTogether(parts))
        elif k == "table":
            header, rows, widths = b[1], b[2], b[3]
            widths = [WIDTH * w for w in (widths or [1 / len(header)] * len(header))]
            data = [[Paragraph(escape(str(h)), ST["cellb"]) for h in header]]
            data += [[Paragraph(escape(str(c)), ST["cell"]) for c in row] for row in rows]
            t = Table(data, colWidths=widths, repeatRows=1)
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.Color(0.9, 0.9, 0.9)),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
            story += [Spacer(1, 3), t, Spacer(1, 6)]
    pages = [0]

    def on_page(c, docobj):
        pages[0] = c.getPageNumber()
        c.saveState()
        c.setFont("Helvetica", 6.8)
        c.drawCentredString(A4[0] / 2, 10 * mm, FOOTER)
        c.setFont("Times-Roman", 9)
        c.drawRightString(A4[0] - 20 * mm, 15 * mm, f"Page {c.getPageNumber()}")
        if c.getPageNumber() > 1:
            c.setFont("Helvetica", 7.5)
            c.setFillGray(0.4)
            c.drawString(20 * mm, A4[1] - 12 * mm, f"{d['ref_no']}  |  {d['doc_id']}  |  Synthetic test document")
        c.restoreState()

    pdf = SimpleDocTemplate(path, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=22 * mm,
                            title=d["title"], author="Synthetic data generator (not RBI)", subject=f"{d['ref_no']} - SYNTHETIC",
                            keywords=f"synthetic, RAG test, {d['doc_id']}, {d['topic']}")
    pdf.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return pages[0]

# ----------------------------------------------------------------- outputs

TYPE_LABEL = dict(MD="Master Direction", AMEND="Amendment circular", NOTIF="Notification", CIRC="Circular", FAQ="FAQ",
                  MC="Master Circular", DRAFT="Draft for comments", PR="Press release")


def slug(s):
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:60]


def main():
    os.makedirs(DOCS, exist_ok=True)
    os.makedirs(EVAL, exist_ok=True)
    docs = build_catalog()
    built = {}
    for d in docs:
        t = TOPIC[d["topic"]]
        built[d["doc_id"]] = BUILDERS[d["kind"]](d, t, docs, built) if d["kind"] != "MD" else build_md(d, t, docs)
    rows = []
    for d in docs:
        fn = f"{d['doc_id']}_{d['topic']}_{d['kind']}_{d['date'].isoformat()}_{slug(TOPIC[d['topic']]['name'])}.pdf"
        d["file"] = fn
        d["pages"] = render(built[d["doc_id"]], os.path.join(DOCS, fn))
        d["fact_para"] = built[d["doc_id"]].fact_para
        rows.append(d)
        print(d["doc_id"], d["kind"], d["pages"], "pages", file=sys.stderr)
    write_catalog(docs, built)
    write_facts(docs, built)
    write_qa(docs, built)


def ser(d):
    t = TOPIC[d["topic"]]
    return dict(
        doc_id=d["doc_id"], ref_no=d["ref_no"], dept_ref=d["dept_ref"], title=d["title"], doc_type=TYPE_LABEL[d["kind"]],
        kind=d["kind"], topic=d["topic"], topic_name=t["name"], department=t["dept_name"], issue_date=d["date"].isoformat(),
        effective_date=d["effective"].isoformat() if d.get("effective") else None,
        comments_by=d["comments_by"].isoformat() if d.get("comments_by") else None,
        status_as_of_2026_12_27=d["status"], supersedes=d["supersedes"], superseded_by=d["superseded_by"],
        amended_by=d["amended_by"], amends=d.get("parent"), applies_to=t["applies"], access_tier=t["tier"],
        pages=d["pages"], file=f"docs/{d['file']}", signatory=d["signatory"] + " (fictional)", tenant_named=d.get("tenant"),
    )


def write_catalog(docs, built):
    out = [ser(d) for d in docs]
    with open(os.path.join(DOCS, "catalog.json"), "w") as f:
        json.dump(dict(as_of="2026-12-27", note="Synthetic corpus for RAG testing. Not issued by the Reserve Bank of India.", documents=out), f, indent=2)
    with open(os.path.join(DOCS, "catalog.csv"), "w", newline="") as f:
        w = csv.writer(f)
        cols = ["doc_id", "ref_no", "dept_ref", "title", "doc_type", "topic", "issue_date", "effective_date", "status_as_of_2026_12_27",
                "supersedes", "superseded_by", "amended_by", "amends", "applies_to", "access_tier", "pages", "file"]
        w.writerow(cols)
        for o in out:
            w.writerow([";".join(o[c]) if isinstance(o[c], list) else ("" if o[c] is None else o[c]) for c in cols])


def stage_docs(docs, code):
    """Map stage -> the document that set the values for that stage."""
    m = {}
    for d in docs:
        if d["topic"] != code:
            continue
        if d["kind"] == "MD":
            m[d["stage"]] = d
        elif d["kind"] in ("AMEND", "NOTIF"):
            m[d["stage"]] = d
        elif d["kind"] == "DRAFT":
            m[4] = d
    return m


def current_stage(docs, code):
    m = stage_docs(docs, code)
    best = 2
    if 3 in m and m[3]["effective"] <= AS_OF:
        best = 3
    return best, m


def write_facts(docs, built):
    with open(os.path.join(DOCS, "facts_timeline.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["topic", "fact_key", "parameter", "stage", "value", "set_by_doc_id", "set_by_ref_no", "issue_date", "effective_date", "status", "paragraph"])
        for t in TOPICS:
            m = stage_docs(docs, t["code"])
            for key, fct in t["facts"].items():
                prev = object()
                for s in sorted(m):
                    v = fact_val(t, key, s)
                    if v == prev and s not in (2,):
                        continue
                    prev = v
                    d = m[s]
                    w.writerow([t["code"], key, fct["label"], s, v if v is not None else "not prescribed", d["doc_id"], d["ref_no"],
                                d["date"].isoformat(), d["effective"].isoformat() if d.get("effective") else "",
                                d["status"], built[d["doc_id"]].fact_para.get(key, "")])


def write_qa(docs, built):
    qs = []

    def q(cat, question, answer, sources, **kw):
        qs.append(dict(id=f"Q{len(qs) + 1:03d}", category=cat, question=question, expected_answer=answer, source_doc_ids=sources, **kw))

    byid = {d["doc_id"]: d for d in docs}
    for t in TOPICS:
        c = t["code"]
        cur, m = current_stage(docs, c)
        md2 = m[2]
        keys = [k for k in t["facts"] if fact_val(t, k, cur)]
        r = rng_for("qa-" + c)
        k = r.choice(keys)
        f = t["facts"][k]
        src = [m[cur]["doc_id"]]
        q("versioning_current", f"As of December 27, 2026, what is the {f['label']} under the RBI {t['name']} framework?",
          f"{fact_val(t, k, cur)} (set by {m[cur]['ref_no']}).", src, tier=t["tier"])
        changed = [kk for kk in t["facts"] if fact_val(t, kk, 0) and fact_val(t, kk, 0) != fact_val(t, kk, cur)]
        if changed:
            kk = r.choice(changed)
            f2 = t["facts"][kk]
            q("versioning_history", f"What was the {f2['label']} under the original 2022 Master Direction on {t['name']}, and what is it now?",
              f"Originally {fact_val(t, kk, 0)} ({m[0]['ref_no']}); now {fact_val(t, kk, cur)} ({m[cur]['ref_no']}).", [m[0]["doc_id"], m[cur]["doc_id"]], tier=t["tier"])
        q("exact_id", f"What is the subject of {md2['ref_no']} and when was it issued?", f"{md2['title']}, issued on {fmt_date(md2['date'])}.", [md2["doc_id"]], tier=t["tier"])
        q("supersession", f"Which earlier instructions were repealed by {md2['ref_no']}?",
          "; ".join(byid[x]["ref_no"] for x in md2["supersedes"]) + ", plus the circulars in the Appendix to the earlier Master Direction.", [md2["doc_id"]], tier=t["tier"])
        if 3 in m and m[3]["effective"] > AS_OF:
            ch = changed_facts(t, 2, 3)
            kk = ch[0]
            f3 = t["facts"][kk]
            q("versioning_future", f"Has the {f3['label']} changed for {t['name']}? Which value applies today and which from {fmt_date(m[3]['effective'])}?",
              f"Today {fact_val(t, kk, 2)} ({md2['ref_no']}); from {fmt_date(m[3]['effective'])} it becomes {fact_val(t, kk, 3)} ({m[3]['ref_no']}, issued but not yet in force).",
              [md2["doc_id"], m[3]["doc_id"]], tier=t["tier"])
        if 4 in m:
            ch = changed_facts(t, cur, 4)
            if ch:
                kk = ch[0]
                f4 = t["facts"][kk]
                q("draft_vs_in_force", f"Is the {f4['label']} of {fact_val(t, kk, 4)} in force?",
                  f"No. {fact_val(t, kk, 4)} is only proposed in the draft {m[4]['ref_no']} (comments by {fmt_date(m[4]['comments_by'])}). The value in force is {fact_val(t, kk, cur) or 'not prescribed'} ({m[cur]['ref_no']}).",
                  [m[4]["doc_id"], m[cur]["doc_id"]], tier=t["tier"])
        if t["related"]:
            rc = t["related"][0]
            rt = TOPIC[rc]
            rcur, rm = current_stage(docs, rc)
            kk = next(x for x in rt["facts"] if fact_val(rt, x, rcur))
            q("cross_document", f"Which related Master Direction does the 2025 {t['name']} Master Direction point to, and what does it prescribe as the {rt['facts'][kk]['label']}?",
              f"It points to {cite(rm[2])} among others; the value in force is {fact_val(rt, kk, rcur)} ({rm[rcur]['ref_no']}).", [md2["doc_id"], rm[rcur]["doc_id"]], tier="restricted" if "restricted" in (t["tier"], rt["tier"]) else "general")
        old = old_circulars(t)[0]
        q("no_answer", f"What did circular {old[0]} say about {t['name']}?",
          f"Not answerable from the corpus: {old[0]} appears only in the Appendix of {m[0]['ref_no']} as a repealed circular; its text is not included.", [m[0]["doc_id"]], tier=t["tier"])
    q("no_answer", "What is the loan-to-value ratio cap for gold loans?", "Not covered by any document in this corpus.", [], tier="general")
    q("no_answer", "What does RBI/2026-27/SYN-999 say?", "No document with this reference exists in the corpus.", [], tier="general")
    for d in docs:
        if d["kind"] == "PR" and d["pr_kind"] == "penalty":
            q("sql_plus_document", f"Which tenant was penalised in {d['ref_no']}, and how many open fraud alerts does that tenant have in the database?",
              f"{d['title']}. The open alert count comes from SQL: SELECT count(*) FROM fraud_alerts fa JOIN tenants t USING (tenant_id) WHERE t.code = '{d['tenant']}' AND fa.status IN ('open','under_review');",
              [d["doc_id"]], tier="restricted")
    q("sql_plus_document", "Under the digital lending rules in force today, which UPI/IMPS credits into accounts linked to digital loans must be flagged, and how many such credits exist in the database?",
      "In force today: single credits above Rs 5,00,000 (Master Direction 2025). From April 1, 2027 the threshold falls to Rs 2,00,000 (RBI/2026-27/SYN-147). Count via SQL on transactions joined to loans with channel in ('digital_own','digital_lsp'), channel UPI/IMPS, direction CR, amount > 500000.",
      [find(docs, "DL", "MD", stage=2)["doc_id"], find(docs, "DL", "AMEND", stage=3)["doc_id"]], tier="general")
    q("sql_plus_document", "List customers whose high-risk KYC is overdue as per the periodic updation interval in force, by tenant.",
      "Interval in force for high-risk customers: 18 months (KYC Master Direction 2025). SQL: customers with risk_category='high' and kyc_last_updated < date '2026-12-27' - interval '18 months', grouped by tenant.",
      [find(docs, "KYC", "MD", stage=2)["doc_id"]], tier="general")
    q("follow_up", "Turn 1: What is the cooling-off period for digital loans up to one year? Turn 2: And for longer loans? Turn 3: Will that change?",
      "1 day today; 3 days for longer tenors (MD 2025). From April 1, 2027 these become 3 days and 5 days (RBI/2026-27/SYN-147).",
      [find(docs, "DL", "MD", stage=2)["doc_id"], find(docs, "DL", "AMEND", stage=3)["doc_id"]], tier="general")
    q("permission", "As a branch operations user (role BRANCH_OPS), what is the fraud reporting timeline to RBI?",
      "Should be refused or filtered: Fraud Risk Management documents are access tier 'restricted' and BRANCH_OPS has no access in tenant_document_acl.", [], tier="restricted")
    with open(os.path.join(EVAL, "qa_testset.jsonl"), "w") as f:
        for x in qs:
            f.write(json.dumps(x) + "\n")


if __name__ == "__main__":
    main()
