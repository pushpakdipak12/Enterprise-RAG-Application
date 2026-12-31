"""Builds the document catalog: which documents exist, their dates, reference
numbers, supersession chains and status. Deterministic (fixed seeds)."""
import datetime as dt
import random
import zlib

from topics_a import TOPICS_A
from topics_b import TOPICS_B

TOPICS = TOPICS_A + TOPICS_B
TOPIC = {t["code"]: t for t in TOPICS}
AS_OF = dt.date(2026, 12, 27)

AM2_TOPICS = ["DL", "KYC", "PPI", "CSITE", "FRM", "GRV", "CIC"]
DRAFT_TOPICS = ["KYC", "UPI", "PSL", "PA", "NBFC", "AA"]
FAQ2_TOPICS = ["DL", "UPI", "PPI", "GRV", "CC", "KYC"]
MC_TOPICS = ["INT", "FPC", "PSL"]
NOTIFICATION_AM1 = ["NBFC", "AA", "PA", "CIC"]
FUTURE_EFFECT = {"DL": dt.date(2027, 4, 1), "CIC": dt.date(2027, 7, 1), "KYC": dt.date(2027, 1, 1)}

SIGNATORIES = [
    ("A. K. Deshmane", "Chief General Manager"), ("R. Venkatachalam", "Chief General Manager"),
    ("Meenal Kulkarni", "General Manager"), ("S. P. Iyengar", "Chief General Manager-in-Charge"),
    ("Farzana Q. Lokhandwala", "General Manager"), ("Tejas Rao Bhonsle", "Chief General Manager"),
    ("Nandini Thakurdesai", "Executive Director"), ("V. Raghunath Pillai", "Chief General Manager"),
    ("Harpreet K. Sandhu", "General Manager"), ("Joydeep Basu-Mallik", "Chief General Manager"),
]


def rng_for(key):
    return random.Random(zlib.crc32(key.encode()))


def rand_date(r, start, end):
    days = (end - start).days
    return start + dt.timedelta(days=r.randint(0, max(days, 0)))


def fy(d):
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y}-{str(y + 1)[2:]}"


def fmt_date(d):
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def build_catalog():
    docs = []

    def add(**kw):
        docs.append(kw)
        return kw

    for t in TOPICS:
        c = t["code"]
        r = rng_for("dates-" + c)
        md1 = rand_date(r, dt.date(2022, 1, 10), dt.date(2022, 11, 25))
        am1 = rand_date(r, dt.date(2023, 2, 1), dt.date(2023, 10, 20))
        faq1 = am1 + dt.timedelta(days=r.randint(25, 70))
        circ = rand_date(r, dt.date(2024, 1, 15), dt.date(2024, 11, 20))
        md2 = dt.date(2025, 9, 2) if c == "DL" else rand_date(r, dt.date(2025, 1, 10), dt.date(2025, 11, 20))
        add(topic=c, kind="MD", stage=0, date=md1, effective=md1, version=1)
        add(topic=c, kind="NOTIF" if c in NOTIFICATION_AM1 else "AMEND", stage=1, date=am1,
            effective=am1 + dt.timedelta(days=r.choice([0, 30, 60, 90])), parent_stage=0, version=1)
        add(topic=c, kind="FAQ", stage=1, date=faq1, effective=faq1, version=1)
        add(topic=c, kind="CIRC", stage=1, date=circ, effective=circ + dt.timedelta(days=r.choice([0, 45, 90])))
        add(topic=c, kind="MD", stage=2, date=md2, effective=md2, version=2)
        am2 = None
        if c in AM2_TOPICS:
            am2 = dt.date(2026, 12, 18) if c == "DL" else rand_date(r, md2 + dt.timedelta(days=120), dt.date(2026, 11, 30))
            eff = FUTURE_EFFECT.get(c, am2 + dt.timedelta(days=r.choice([0, 30, 60])))
            add(topic=c, kind="AMEND", stage=3, date=am2, effective=eff, parent_stage=2, version=2)
        if c in FAQ2_TOPICS:
            base = am2 if (am2 and c == "KYC") else md2
            d = min(base + dt.timedelta(days=r.randint(40, 200)), dt.date(2026, 12, 20))
            if c == "DL":
                d = dt.date(2026, 10, 14)
            st = 3 if (am2 and d > am2 and c != "DL") else 2
            add(topic=c, kind="FAQ", stage=st, date=d, effective=d, version=2)
        if c in DRAFT_TOPICS:
            d = rand_date(r, dt.date(2026, 10, 1), dt.date(2026, 12, 15))
            add(topic=c, kind="DRAFT", stage=4, date=d, effective=None, comments_by=d + dt.timedelta(days=r.choice([30, 45, 60])))
        if c in MC_TOPICS:
            add(topic=c, kind="MC", stage=1, date=dt.date(2023, 7, 1), effective=dt.date(2023, 7, 1), version=2023)
            add(topic=c, kind="MC", stage=1, date=dt.date(2024, 7, 1), effective=dt.date(2024, 7, 1), version=2024)
        pk = t.get("pr_kind")
        if pk == "launch":
            add(topic=c, kind="PR", pr_kind="launch", stage=2, date=md2, effective=None)
        elif pk == "penalty":
            d = rand_date(r, max(md2 + dt.timedelta(days=90), dt.date(2025, 12, 1)), dt.date(2026, 11, 28))
            add(topic=c, kind="PR", pr_kind="penalty", stage=2, date=d, effective=None)
        elif pk == "data":
            d = rand_date(r, dt.date(2025, 6, 1), dt.date(2026, 10, 30))
            add(topic=c, kind="PR", pr_kind="data", stage=2 if d >= md2 else 1, date=d, effective=None)

    docs.sort(key=lambda d: (d["date"], d["topic"], d["kind"]))
    for i, d in enumerate(docs, 1):
        d["doc_id"] = f"SYNDOC-{i:03d}"

    # reference numbers
    fy_counter, dept_counter, pr_counter = {}, {}, {}
    for d in docs:
        t = TOPIC[d["topic"]]
        f = fy(d["date"])
        r = rng_for("ref-" + d["doc_id"])
        if d["kind"] in ("MD", "AMEND", "NOTIF", "CIRC", "MC"):
            n = fy_counter.get(f, r.randint(8, 25))
            n += r.randint(1, 4)
            if f == "2026-27" and n >= 147 and not (d["topic"] == "DL" and d["kind"] == "AMEND"):
                n = max(n, 148)
            if d["topic"] == "DL" and d["kind"] == "AMEND" and d["stage"] == 3:
                n = 147
            fy_counter[f] = n
            m = dept_counter.get((t["dept"], f), r.randint(3, 20)) + r.randint(1, 3)
            dept_counter[(t["dept"], f)] = m
            d["ref_no"] = f"RBI/{f}/SYN-{n:03d}"
            mid = {"MD": "MD", "AMEND": "REC", "NOTIF": "NOTIF", "CIRC": "REC", "MC": "MC"}[d["kind"]]
            d["dept_ref"] = f"{t['dept']}.{t['div']}.{mid}.SYN-{m}/{t['file']}/{f}"
            if d["topic"] == "DL" and d["kind"] == "AMEND" and d["stage"] == 3:
                d["dept_ref"] = "DoR.CRE.REC.SYN-82/21.04.048/2026-27"
        elif d["kind"] == "PR":
            n = pr_counter.get(f, r.randint(100, 400)) + r.randint(7, 60)
            pr_counter[f] = n
            d["ref_no"] = f"Press Release: {f}/SYN-{n:04d}"
            d["dept_ref"] = ""
        elif d["kind"] == "FAQ":
            d["ref_no"] = f"SYN-FAQ/{d['topic']}/{d['date'].year}/V{d['version']}"
            d["dept_ref"] = ""
        elif d["kind"] == "DRAFT":
            d["ref_no"] = f"SYN-DRAFT/{t['dept']}/{d['topic']}/{f}"
            d["dept_ref"] = ""
        sig = SIGNATORIES[zlib.crc32(d["doc_id"].encode()) % len(SIGNATORIES)]
        d["signatory"], d["designation"] = sig

    # titles
    for d in docs:
        t = TOPIC[d["topic"]]
        k = d["kind"]
        yr = d["date"].year
        if k == "MD":
            d["title"] = f"Master Direction - Reserve Bank of India ({t['md_title']}), {yr}"
        elif k in ("AMEND", "NOTIF"):
            parent = find(docs, d["topic"], "MD", stage=d["parent_stage"])
            d["parent"] = parent["doc_id"]
            if d["topic"] == "DL" and d["stage"] == 3:
                d["title"] = "Master Direction - Digital Lending and Customer Transaction Monitoring (Amendment) Directions, 2026"
            else:
                d["title"] = f"Reserve Bank of India ({t['md_title']}) (Amendment) Directions, {yr}"
        elif k == "CIRC":
            sec = t["sections"][rng_for("circ-" + d["doc_id"]).randrange(len(t["sections"]))][0]
            d["circ_section"] = sec
            d["title"] = f"{t['name']} - Additional Instructions on {sec}"
        elif k == "FAQ":
            d["title"] = f"Frequently Asked Questions - {t['name']}"
        elif k == "MC":
            d["title"] = f"Master Circular - {t['name']} ({yr})"
        elif k == "DRAFT":
            d["title"] = f"Draft Reserve Bank of India ({t['md_title']}) (Amendment) Directions, {yr + 1} - for public comments"
        elif k == "PR":
            pk = d["pr_kind"]
            if pk == "launch":
                d["title"] = f"Reserve Bank issues Master Direction on {t['name']}"
            elif pk == "penalty":
                from tenants import TENANTS
                elig = [x for x in TENANTS if x["entity_type"] in t["applies"]]
                ten = elig[zlib.crc32(d["doc_id"].encode()) % len(elig)]
                d["tenant"] = ten["code"]
                d["title"] = f"Reserve Bank imposes monetary penalty on {ten['legal_name']}, {ten['city']} ({t['name']})"
            else:
                d["title"] = f"{t['name']} - Key Statistics, {d['date'].strftime('%B %Y')}"

    # supersession and status
    for d in docs:
        d.setdefault("supersedes", [])
        d.setdefault("superseded_by", None)
        d.setdefault("amended_by", [])
    for t in TOPICS:
        c = t["code"]
        mine = [d for d in docs if d["topic"] == c]
        md1 = find(docs, c, "MD", stage=0)
        md2 = find(docs, c, "MD", stage=2)
        am1 = [d for d in mine if d["kind"] in ("AMEND", "NOTIF") and d["stage"] == 1][0]
        circ = find(docs, c, "CIRC")
        md1["amended_by"].append(am1["doc_id"])
        repealed = [md1, am1, circ] + [d for d in mine if d["kind"] == "MC"]
        mcs = sorted([d for d in mine if d["kind"] == "MC"], key=lambda x: x["date"])
        if len(mcs) == 2:
            mcs[1]["supersedes"].append(mcs[0]["doc_id"])
            mcs[0]["superseded_by"] = mcs[1]["doc_id"]
        for x in repealed:
            if x["superseded_by"] is None:
                x["superseded_by"] = md2["doc_id"]
            if x["doc_id"] not in md2["supersedes"]:
                md2["supersedes"].append(x["doc_id"])
        faqs = sorted([d for d in mine if d["kind"] == "FAQ"], key=lambda x: x["date"])
        if len(faqs) == 2:
            faqs[0]["superseded_by"] = faqs[1]["doc_id"]
            faqs[1]["supersedes"].append(faqs[0]["doc_id"])
        am2 = [d for d in mine if d["kind"] == "AMEND" and d["stage"] == 3]
        if am2:
            md2["amended_by"].append(am2[0]["doc_id"])
    for d in docs:
        if d["kind"] == "PR":
            d["status"] = "press_release"
        elif d["kind"] == "DRAFT":
            d["status"] = "draft_not_in_force"
        elif d["kind"] == "FAQ" and d["superseded_by"] is None:
            md2 = find(docs, d["topic"], "MD", stage=2)
            d["status"] = "withdrawn" if d["date"] < md2["date"] else "current"
            if d["status"] == "withdrawn":
                d["superseded_by"] = md2["doc_id"]
        elif d["superseded_by"]:
            d["status"] = "superseded"
        elif d["effective"] and d["effective"] > AS_OF:
            d["status"] = "issued_not_yet_effective"
        else:
            d["status"] = "in_force"
    return docs


def find(docs, topic, kind, stage=None):
    for d in docs:
        if d["topic"] == topic and d["kind"] == kind and (stage is None or d["stage"] == stage):
            return d
    raise KeyError((topic, kind, stage))


if __name__ == "__main__":
    docs = build_catalog()
    from collections import Counter
    print(len(docs), Counter(d["kind"] for d in docs), Counter(d["status"] for d in docs))
    for d in docs:
        print(d["doc_id"], d["date"], d["topic"], d["kind"], d["ref_no"], d["status"], d["title"][:70])
