"""Generates synthetic seed data (CSV) for sql/schema.sql.

Run after gen_docs.py (it reads docs/catalog.json and docs/facts_timeline.csv so that
regulatory references in alerts point to real documents of the synthetic corpus).
Output: ../sql/data/*.csv. All values are fictional.
"""
import csv
import datetime as dt
import json
import os
import random

from faker import Faker

from tenants import TENANTS

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "sql", "data")
AS_OF = dt.date(2026, 12, 27)
R = random.Random(20261227)
fake = Faker("en_IN")
Faker.seed(20261227)

TENANT_REGION = {
    "TRNG": [("Pune", "Pune", "Maharashtra", "411"), ("Mumbai", "Mumbai", "Maharashtra", "400"), ("Nashik", "Nashik", "Maharashtra", "422"), ("Nagpur", "Nagpur", "Maharashtra", "440"), ("Bengaluru", "Bengaluru Urban", "Karnataka", "560")],
    "VDKS": [("Kolhapur", "Kolhapur", "Maharashtra", "416"), ("Ichalkaranji", "Kolhapur", "Maharashtra", "416"), ("Belagavi", "Belagavi", "Karnataka", "590"), ("Sangli", "Sangli", "Maharashtra", "416")],
    "ARND": [("Sangli", "Sangli", "Maharashtra", "416"), ("Miraj", "Sangli", "Maharashtra", "416"), ("Islampur", "Sangli", "Maharashtra", "415"), ("Tasgaon", "Sangli", "Maharashtra", "416")],
    "PGST": [("Bengaluru", "Bengaluru Urban", "Karnataka", "560"), ("Mysuru", "Mysuru", "Karnataka", "570"), ("Hubballi", "Dharwad", "Karnataka", "580"), ("Chennai", "Chennai", "Tamil Nadu", "600")],
    "KSTJ": [("Satara", "Satara", "Maharashtra", "415"), ("Karad", "Satara", "Maharashtra", "415"), ("Wai", "Satara", "Maharashtra", "412"), ("Phaltan", "Satara", "Maharashtra", "415")],
    "NLPL": [("Coimbatore", "Coimbatore", "Tamil Nadu", "641"), ("Tiruppur", "Tiruppur", "Tamil Nadu", "641"), ("Erode", "Erode", "Tamil Nadu", "638"), ("Madurai", "Madurai", "Tamil Nadu", "625")],
}
SIZE = {"TRNG": (14, 900), "VDKS": (10, 600), "ARND": (8, 450), "PGST": (6, 500), "KSTJ": (5, 300), "NLPL": (4, 400)}

ROLES = [
    ("SUPER_ADMIN", "Platform administrator", "Manages tenant configuration; no customer data access by default", 5),
    ("COMPLIANCE_OFFICER", "Chief Compliance Officer / compliance team", "Reads all regulatory documents including restricted topics", 5),
    ("RISK_ANALYST", "Risk and fraud analyst", "Reviews fraud alerts; reads restricted fraud and cyber documents", 4),
    ("PRINCIPAL_OFFICER", "Principal Officer (AML)", "Files CTR/STR; reads KYC/AML documents", 4),
    ("CREDIT_MANAGER", "Credit manager", "Sanctions loans; reads lending documents", 3),
    ("BRANCH_MANAGER", "Branch manager", "Branch operations and customer service", 3),
    ("BRANCH_OPS", "Branch operations staff", "Account opening and servicing; general documents only", 2),
    ("GRIEVANCE_OFFICER", "Grievance redressal officer", "Handles complaints; reads customer protection documents", 3),
    ("IT_SECURITY", "IT security / CISO office", "Reads cyber security and outsourcing documents", 4),
    ("AUDITOR", "Internal auditor", "Read-only access to all documents and audit logs", 4),
]
ROLE_TOPICS = {
    "SUPER_ADMIN": set(), "COMPLIANCE_OFFICER": "ALL", "AUDITOR": "ALL",
    "RISK_ANALYST": {"FRM", "KYC", "CSITE", "DL", "UPI", "CIC", "PPI"},
    "PRINCIPAL_OFFICER": {"KYC", "FRM", "PA", "PPI"},
    "CREDIT_MANAGER": {"DL", "NBFC", "INT", "PSL", "CLM", "FPC", "CIC", "CC"},
    "BRANCH_MANAGER": {"KYC", "DL", "UPI", "PPI", "INT", "PSL", "GRV", "FPC", "CC", "AA"},
    "BRANCH_OPS": {"KYC", "UPI", "PPI", "GRV", "CC", "AA"},
    "GRIEVANCE_OFFICER": {"GRV", "UPI", "CC", "DL", "FPC", "CIC"},
    "IT_SECURITY": {"CSITE", "OUT", "DATA", "AA", "UPI"},
}
ROLE_MIX = ["BRANCH_OPS"] * 10 + ["BRANCH_MANAGER"] * 2 + ["CREDIT_MANAGER"] * 3 + ["RISK_ANALYST"] * 2 + ["GRIEVANCE_OFFICER"] + ["COMPLIANCE_OFFICER", "PRINCIPAL_OFFICER", "IT_SECURITY", "AUDITOR"]

OCCUPATIONS = ["Salaried - private sector", "Salaried - government", "Self-employed professional", "Farmer", "Small trader", "Student", "Homemaker", "Retired", "Shop owner", "Transporter", "Dairy farmer", "Software engineer", "Teacher", "Contractor"]
BANKS_CP = ["Tarangini Bank", "Vedaksha SFB", "Arunodaya Sahakari Bank", "Nilgiri Paylite PB", "Other bank (synthetic)", "Krishnadeep Bank (synthetic)", "Sahyadri Union Bank (synthetic)"]


def d(x):
    return x.isoformat() if x else ""


def ts(x):
    return x.strftime("%Y-%m-%d %H:%M:%S+05:30") if x else ""


def rdate(a, b):
    return a + dt.timedelta(days=R.randint(0, max(0, (b - a).days)))


def rts(a, b):
    day = rdate(a, b)
    return dt.datetime(day.year, day.month, day.day, R.randint(7, 22), R.randint(0, 59), R.randint(0, 59))


def mobile():
    return f"+91 55{R.randint(100, 999)} {R.randint(10000, 99999)}"


def pg_array(xs):
    return "{" + ",".join(xs) + "}"


class W:
    def __init__(self):
        os.makedirs(OUT, exist_ok=True)
        self.files = {}
        self.counts = {}

    def write(self, table, cols, rows):
        with open(os.path.join(OUT, f"{table}.csv"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for r in rows:
                w.writerow(["" if v is None else v for v in r])
        self.counts[table] = len(rows)


def load_refs():
    refs = {}
    with open(os.path.join(ROOT, "docs", "facts_timeline.csv")) as f:
        for row in csv.DictReader(f):
            refs[(row["topic"], row["fact_key"], int(row["stage"]))] = f"{row['set_by_ref_no']} para {row['paragraph'] or 'n/a'}"
    return refs


def main():
    w = W()
    refs = load_refs()

    def ref(topic, key, stage=2):
        for s in (stage, 2, 1, 0):
            if (topic, key, s) in refs:
                return refs[(topic, key, s)]
        return None

    # tenants
    trows = []
    for t in TENANTS:
        trows.append([t["tenant_id"], t["code"], t["legal_name"], t["entity_type"], t["nbfc_layer"],
                      f"SYN-LIC-{t['entity_type']}-{1000 + t['tenant_id'] * 37}", f"U65SYN{t['tenant_id']:02d}MH2009PLC{100000 + t['tenant_id'] * 4111}",
                      t["city"], t["state"], d(dt.date(2024, R.randint(1, 12), R.randint(1, 28))), "active", "ap-south-1"])
    w.write("tenants", ["tenant_id", "code", "legal_name", "entity_type", "nbfc_layer", "licence_no", "cin_synthetic", "registered_city", "state", "onboarded_on", "status", "data_region"], trows)
    w.write("roles", ["role_code", "role_name", "description", "clearance_level"], ROLES)

    # rag documents + ACL
    cat = json.load(open(os.path.join(ROOT, "docs", "catalog.json")))["documents"]
    w.write("rag_documents", ["doc_id", "ref_no", "dept_ref", "title", "doc_type", "topic", "issue_date", "effective_date", "status", "supersedes", "superseded_by", "amends", "access_tier", "applies_to", "pages", "file_path"],
            [[x["doc_id"], x["ref_no"], x["dept_ref"] or None, x["title"], x["doc_type"], x["topic"], x["issue_date"], x["effective_date"], x["status_as_of_2026_12_27"],
              pg_array(x["supersedes"]), x["superseded_by"], x["amends"], x["access_tier"], pg_array(x["applies_to"]), x["pages"], x["file"]] for x in cat])
    topics = sorted({x["topic"] for x in cat})
    tier = {x["topic"]: x["access_tier"] for x in cat}
    applies = {x["topic"]: set(x["applies_to"]) for x in cat}
    acl = []
    for t in TENANTS:
        for role, *_ in ROLES:
            allowed = ROLE_TOPICS[role]
            for tp in topics:
                ok = (allowed == "ALL" or tp in allowed) and t["entity_type"] in applies[tp] | ({"NBFC"} if tp == "AA" else set())
                if tp in ("FRM", "CSITE", "OUT") and role in ("BRANCH_OPS", "BRANCH_MANAGER", "CREDIT_MANAGER", "GRIEVANCE_OFFICER"):
                    ok = False
                acl.append([t["tenant_id"], role, tp, tier[tp], ok])
    w.write("tenant_document_acl", ["tenant_id", "role_code", "topic", "access_tier", "can_read"], acl)

    # branches
    branches, by_tenant_br = [], {}
    bid = 0
    for t in TENANTS:
        nb, _ = SIZE[t["code"]]
        by_tenant_br[t["tenant_id"]] = []
        for i in range(1, nb + 1):
            bid += 1
            city, dist, st, pin = TENANT_REGION[t["code"]][(i - 1) % len(TENANT_REGION[t["code"]])]
            btype = "digital" if (t["entity_type"] == "PB" and i == 1) else R.choice(["metro", "urban", "semi-urban", "rural"] if city in ("Pune", "Mumbai", "Bengaluru", "Chennai") else ["urban", "semi-urban", "rural", "rural"])
            branches.append([bid, t["tenant_id"], f"BR{i:03d}", f"{t['code']}0SYN{i:03d}", f"{city} {R.choice(['Main', 'Market Yard', 'Station Road', 'MIDC', 'Camp', 'Peth', 'Gandhi Chowk', 'Bus Stand'])} Branch",
                             city, dist, st, f"{pin}{R.randint(0, 999):03d}", btype, d(rdate(dt.date(2005, 1, 1), dt.date(2023, 12, 31))), True])
            by_tenant_br[t["tenant_id"]].append((bid, city, dist, st, pin))
    w.write("branches", ["branch_id", "tenant_id", "branch_code", "ifsc_synthetic", "name", "city", "district", "state", "pincode", "branch_type", "opened_on", "is_active"], branches)

    # users
    users, by_tenant_users, uid = [], {}, 0
    for t in TENANTS:
        by_tenant_users[t["tenant_id"]] = {}
        n = SIZE[t["code"]][0] * 4 + 8
        for i in range(n):
            uid += 1
            role = ROLE_MIX[i % len(ROLE_MIX)] if i >= 3 else ["COMPLIANCE_OFFICER", "SUPER_ADMIN", "AUDITOR"][i]
            br = R.choice(by_tenant_br[t["tenant_id"]])[0] if role in ("BRANCH_OPS", "BRANCH_MANAGER") else None
            name = fake.name()
            users.append([uid, t["tenant_id"], br, f"{t['code']}E{1000 + i}", name, f"{name.lower().replace(' ', '.').replace('..', '.')}@{t['code'].lower()}.example.in", role,
                          {"BRANCH_OPS": "Operations", "BRANCH_MANAGER": "Operations", "CREDIT_MANAGER": "Credit", "RISK_ANALYST": "Risk", "GRIEVANCE_OFFICER": "Customer Service",
                           "COMPLIANCE_OFFICER": "Compliance", "PRINCIPAL_OFFICER": "Compliance", "IT_SECURITY": "IT", "AUDITOR": "Internal Audit", "SUPER_ADMIN": "IT"}[role],
                          R.random() > 0.04, d(rdate(dt.date(2010, 1, 1), dt.date(2026, 6, 30))), ts(rts(dt.date(2026, 11, 1), dt.date(2026, 12, 26)))])
            by_tenant_users[t["tenant_id"]].setdefault(role, []).append(uid)
    w.write("app_users", ["user_id", "tenant_id", "branch_id", "employee_code", "full_name", "email", "role_code", "department", "is_active", "joined_on", "last_login_at"], users)

    # customers + kyc docs
    customers, kycdocs, cust_by_tenant = [], [], {}
    cid = kid = 0
    for t in TENANTS:
        cust_by_tenant[t["tenant_id"]] = []
        for i in range(SIZE[t["code"]][1] * 1):
            cid += 1
            br = R.choice(by_tenant_br[t["tenant_id"]])
            ctype = R.choices(["individual", "sole_proprietor", "partnership", "company", "trust"], [86, 8, 2, 3, 1])[0]
            if ctype == "individual":
                g = R.choice("MMF")
                g = "O" if R.random() < 0.005 else g
                name = fake.name_male() if g == "M" else fake.name_female()
                dob = rdate(dt.date(1950, 1, 1), dt.date(2006, 12, 1))
            else:
                g, dob = None, None
                name = f"{fake.last_name()} {R.choice(['Traders', 'Enterprises', 'Agro Industries', 'Textiles', 'Logistics', 'Foods', 'Engineering Works'])}" + (" Pvt Ltd (synthetic)" if ctype == "company" else "")
            risk = R.choices(["low", "medium", "high"], [70, 23, 7])[0]
            pep = risk == "high" and R.random() < 0.15
            since = rdate(dt.date(2012, 1, 1), dt.date(2026, 9, 30))
            months_back = {"high": R.choice([3, 8, 12, 16, 20, 26, 30]), "medium": R.choice([10, 30, 60, 80, 90]), "low": R.choice([12, 40, 80, 110, 125])}[risk]
            kyc_upd = max(since, AS_OF - dt.timedelta(days=30 * months_back + R.randint(0, 25)))
            kmode = R.choices(["in_person", "v_cip", "otp_ekyc", "ckyc", "digilocker"], [50, 15, 10, 15, 10])[0]
            kstat = "minimum" if kmode == "otp_ekyc" else "full"
            if risk == "high" and months_back > 18 and R.random() < 0.5:
                kstat = "pending_update"
            if risk == "high" and months_back >= 26 and R.random() < 0.4:
                kstat = "partially_frozen"
            first = name.split()[0].lower()
            customers.append([cid, t["tenant_id"], br[0], ctype, name, g, d(dob), f"XXXXX{R.randint(1000, 9999)}X", f"PANTOK-{t['code']}-{cid:06d}",
                              f"XXXX XXXX {R.randint(1000, 9999)}" if ctype == "individual" else None, f"SYN{R.randint(10**10, 10**11 - 1)}",
                              mobile(), f"{first}{cid}@example.com" if R.random() > 0.1 else None, f"{R.randint(1, 400)}, {fake.street_name()}",
                              br[1], br[2], br[3], f"{br[4]}{R.randint(0, 999):03d}", R.choice(OCCUPATIONS) if ctype == "individual" else "Business",
                              round(R.lognormvariate(13, 0.8), 2), risk, pep, kstat, kmode, d(kyc_upd), d(since), R.random() < 0.03, "active" if R.random() > 0.02 else "inactive"])
            cust_by_tenant[t["tenant_id"]].append((cid, br[0], ctype, risk, since, name))
            ndocs = 2 if ctype == "individual" else 3
            for dt_ in (["PAN", R.choice(["AADHAAR_OFFLINE_XML", "PASSPORT", "VOTER_ID", "DRIVING_LICENCE"])] if ctype == "individual" else ["PAN", "GST_CERTIFICATE", "INCORPORATION_CERT"])[:ndocs]:
                kid += 1
                ver = rts(since, min(AS_OF, since + dt.timedelta(days=5)))
                exp = d(ver.date() + dt.timedelta(days=365 * R.choice([5, 10]))) if dt_ in ("PASSPORT", "DRIVING_LICENCE") else None
                kycdocs.append([kid, t["tenant_id"], cid, dt_, f"XXXX{R.randint(1000, 9999)}", kmode, R.choice(by_tenant_users[t["tenant_id"]].get("BRANCH_OPS", [None])), ts(ver), exp,
                                "expired" if exp and exp < d(AS_OF) else "verified"])
    w.write("customers", ["customer_id", "tenant_id", "home_branch_id", "customer_type", "full_name", "gender", "date_of_birth", "pan_masked", "pan_token", "aadhaar_masked", "ckyc_id_synthetic",
                          "mobile_synthetic", "email", "address_line", "city", "district", "state", "pincode", "occupation", "annual_income", "risk_category", "pep_flag", "kyc_status", "kyc_mode",
                          "kyc_last_updated", "customer_since", "is_nri", "status"], customers)
    w.write("kyc_documents", ["kyc_doc_id", "tenant_id", "customer_id", "doc_type", "doc_number_masked", "verification_mode", "verified_by", "verified_at", "expiry_date", "status"], kycdocs)

    # accounts
    accounts, acc_by_cust, acc_info = [], {}, {}
    aid = 0
    for t in TENANTS:
        bank_like = t["entity_type"] in ("SCB", "SFB", "UCB", "PB")
        for (cid_, br, ctype, risk, since, name) in cust_by_tenant[t["tenant_id"]]:
            types = []
            if bank_like:
                types.append("current" if ctype != "individual" else "savings")
                if t["entity_type"] != "PB" and R.random() < 0.35:
                    types.append(R.choice(["term_deposit", "recurring_deposit"]))
                if t["entity_type"] == "PB" and R.random() < 0.5:
                    types.append("ppi_wallet")
            else:
                types.append("savings")  # NBFC: repayment/escrow-linked virtual account (synthetic simplification)
            for at in types:
                aid += 1
                op = rdate(since, min(AS_OF - dt.timedelta(days=30), since + dt.timedelta(days=900)))
                bal = round(R.lognormvariate(10.5, 1.3), 2)
                status = R.choices(["active", "dormant", "frozen", "closed"], [88, 7, 1, 4])[0]
                accounts.append([aid, t["tenant_id"], cid_, br, f"{t['code']}{br:03d}{aid:09d}", at, {"savings": "SB-GEN", "current": "CA-BIZ", "term_deposit": "TD-STD", "recurring_deposit": "RD-STD", "ppi_wallet": "PPI-FULL"}[at],
                                 "INR", d(op), status, bal, round(bal * R.uniform(0.6, 1.2), 2), {"savings": 3.0, "current": 0.0, "term_deposit": 7.1, "recurring_deposit": 6.8, "ppi_wallet": 0.0}[at],
                                 at == "savings" and R.random() < 0.1, R.random() < 0.7, None])
                acc_by_cust.setdefault(cid_, []).append(aid)
                acc_info[aid] = dict(tenant=t["tenant_id"], cust=cid_, type=at, opened=op, status=status, bal=bal, br=br)

    # LSPs
    lsps, lsp_by_tenant = [], {}
    lid = 0
    for t in TENANTS:
        if t["entity_type"] in ("PB",):
            continue
        lsp_by_tenant[t["tenant_id"]] = []
        for i in range(R.randint(2, 4)):
            lid += 1
            nm = R.choice(["Kwikrin", "Paisaroute", "Udhaarly", "Creditbeej", "Rinsetu", "Loanpatra", "Mudramitra", "Arthyaan"]) + f" {R.choice(['Tech', 'Fintech', 'Digital'])} Pvt Ltd (synthetic)"
            lsps.append([lid, t["tenant_id"], nm, nm.split()[0] + " App", f"https://{nm.split()[0].lower()}.example.com", fake.name(), f"grievance@{nm.split()[0].lower()}.example.com",
                         R.random() > 0.12, R.choice([0, 2.5, 3, 5, 5, 6]), d(rdate(dt.date(2022, 6, 1), dt.date(2025, 12, 31))), R.choices(["active", "suspended", "terminated"], [85, 10, 5])[0]])
            lsp_by_tenant[t["tenant_id"]].append(lid)
    w.write("lending_service_providers", ["lsp_id", "tenant_id", "name", "dla_name", "website", "grievance_officer", "grievance_email", "data_stored_in_india", "dlg_cover_pct", "onboarded_on", "status"], lsps)

    # loans + repayments
    loans, reps, loan_info = [], [], {}
    lnid = rpid = 0
    lending = [t for t in TENANTS if t["entity_type"] != "PB"]
    for t in lending:
        custs = cust_by_tenant[t["tenant_id"]]
        nloans = int(len(custs) * (0.75 if t["entity_type"] == "NBFC" else 0.35))
        for (cid_, br, ctype, risk, since, name) in R.sample(custs, nloans):
            lnid += 1
            prod = R.choice(["personal", "personal", "gold", "msme", "home", "vehicle", "education", "bnpl", "credit_line"] + (["kcc"] if t["entity_type"] in ("UCB", "SFB") else []))
            chan = R.choices(["branch", "digital_own", "digital_lsp", "co_lending"], [45, 20, 25, 10])[0] if prod not in ("home", "kcc") else "branch"
            if chan == "co_lending" and t["entity_type"] not in ("NBFC", "SCB", "SFB"):
                chan = "branch"
            amt = {"personal": (25000, 800000), "gold": (20000, 500000), "msme": (200000, 5000000), "home": (1500000, 7500000), "vehicle": (300000, 1500000),
                   "education": (200000, 2500000), "bnpl": (2000, 60000), "credit_line": (10000, 300000), "kcc": (50000, 300000)}[prod]
            sanc = round(R.uniform(*amt), -2)
            sdate = rdate(max(since, dt.date(2023, 1, 1)), dt.date(2026, 12, 10))
            ddate = sdate + dt.timedelta(days=R.randint(0, 6))
            ten = {"personal": R.choice([6, 12, 24, 36]), "gold": 12, "msme": R.choice([24, 36, 60]), "home": R.choice([180, 240]), "vehicle": R.choice([36, 60]),
                   "education": 84, "bnpl": R.choice([3, 6]), "credit_line": 12, "kcc": 12}[prod]
            rate = round(R.uniform(8.4, 26.0) if prod in ("personal", "bnpl", "credit_line") else R.uniform(8.2, 14.5), 2)
            rtype = "fixed" if prod in ("personal", "bnpl", "gold", "credit_line") else R.choice(["floating_eblr", "floating_mclr"])
            digital = chan in ("digital_own", "digital_lsp")
            cool = (1 if ten <= 12 else 3) if digital else None
            kfs = True if digital else R.random() > 0.05
            if digital and R.random() < 0.04:
                kfs = False
            rep_acc = acc_by_cust.get(cid_, [None])[0]
            emi = round(sanc * (rate / 1200) / (1 - (1 + rate / 1200) ** (-ten)), 2)
            months_elapsed = max(0, (AS_OF - ddate).days // 30)
            status, closed, docs_rel = "active", None, None
            outst = round(max(0, sanc * (1 - months_elapsed / ten)), 2)
            if months_elapsed >= ten:
                status, closed, outst = "closed", ddate + dt.timedelta(days=30 * ten), 0
            if digital and R.random() < 0.03:
                status, closed, outst = "prepaid_in_cooling_off", ddate + dt.timedelta(days=R.randint(0, 6)), 0
            if status in ("closed",) and prod in ("home", "msme", "vehicle", "gold"):
                docs_rel = closed + dt.timedelta(days=R.choice([3, 7, 12, 20, 28, 35, 48, 75]))
                if docs_rel > AS_OF:
                    docs_rel = None
            dpd = 0 if status != "active" else R.choices([0, 0, 0, 0, 5, 15, 35, 65, 95, 140], k=1)[0]
            cls = "standard" if dpd == 0 else "SMA-0" if dpd <= 30 else "SMA-1" if dpd <= 60 else "SMA-2" if dpd <= 90 else "NPA"
            if t["nbfc_layer"] == "BL" and 90 < dpd <= 120:
                cls = "SMA-2"
            co_t = co_sh = None
            if chan == "co_lending":
                co_t = R.choice([x["tenant_id"] for x in TENANTS if x["tenant_id"] != t["tenant_id"] and x["entity_type"] in ("SCB", "SFB", "NBFC")])
                co_sh = R.choice([80, 80, 70, 90])
            psl = R.choice(["agriculture", "msme_micro", "education", "housing", "weaker_sections", None]) if prod in ("kcc", "msme", "education", "home", "gold") else None
            lsp = R.choice(lsp_by_tenant[t["tenant_id"]]) if chan == "digital_lsp" else None
            loans.append([lnid, t["tenant_id"], cid_, br, rep_acc, lsp, prod, chan, sanc, sanc, rate, round(rate + R.uniform(0.3, 4.5), 2) if digital else None, rtype,
                          R.randint(150, 450) if rtype == "floating_eblr" else None, ten, d(sdate), d(ddate), cool, kfs, ts(dt.datetime.combine(sdate, dt.time(11, 0))) if kfs else None,
                          emi, outst, dpd, cls, psl, co_t, co_sh, status, d(closed), d(docs_rel)])
            loan_info[lnid] = dict(tenant=t["tenant_id"], cust=cid_, acc=rep_acc, chan=chan, ddate=ddate, ten=ten, emi=emi, status=status, closed=closed, sanc=sanc)
            for k in range(1, min(ten, months_elapsed) + 1):
                due = ddate + dt.timedelta(days=30 * k)
                if due > AS_OF or (closed and due > closed):
                    break
                rpid += 1
                late = R.random() < 0.08
                paid_on = None if (dpd > 30 and k == min(ten, months_elapsed)) else due + dt.timedelta(days=R.randint(5, 40) if late else R.randint(-2, 0))
                third = R.random() < (0.06 if digital else 0.015)
                reps.append([rpid, t["tenant_id"], lnid, d(due), d(paid_on), emi, emi if paid_on else 0, R.choice(["NACH", "NACH", "UPI", "IMPS"]) if paid_on else None, third,
                             f"XXXXXX{R.randint(1000, 9999)}" if third else None])
    w.write("loans", ["loan_id", "tenant_id", "customer_id", "branch_id", "repayment_account_id", "lsp_id", "product", "channel", "sanctioned_amount", "disbursed_amount", "interest_rate", "apr",
                      "rate_type", "spread_bps", "tenure_months", "sanction_date", "disbursal_date", "cooling_off_days", "kfs_issued", "kfs_issued_at", "emi", "outstanding_principal", "dpd",
                      "asset_class", "psl_category", "co_lender_tenant_id", "co_lender_share_pct", "status", "closed_on", "documents_released_on"], loans)
    w.write("loan_repayments", ["repayment_id", "tenant_id", "loan_id", "due_date", "paid_on", "amount_due", "amount_paid", "mode", "payer_is_third_party", "payer_account_masked"], reps)

    # transactions
    txns = []
    tid = 0
    plants = []
    digital_accs = [li["acc"] for li in loan_info.values() if li["chan"] in ("digital_own", "digital_lsp") and li["acc"]]
    big_credit_accs = set(R.sample(digital_accs, min(70, len(digital_accs))))
    cash_accs = set(R.sample([a for a, v in acc_info.items() if v["type"] in ("current", "savings") and v["status"] == "active"], 60))

    def add_txn(aid_, when, chan, dirn, amt, status="success", cp=None, reason=None, narr=None, intl=False):
        nonlocal tid
        tid += 1
        info = acc_info[aid_]
        info["bal"] = round(info["bal"] + (amt if dirn == "CR" else -amt) if status == "success" else info["bal"], 2)
        cpn = cp or (fake.name() if R.random() < 0.7 else fake.company())
        cref = (f"{cpn.split()[0].lower()}{R.randint(1, 999)}@syn" if chan in ("UPI", "UPI_LITE") else f"XXXXXX{R.randint(1000, 9999)}") if chan not in ("CASH", "ATM") else None
        mcc = R.choice(["5411", "5812", "5541", "4900", "5732", "5999", "8062", "8220", "4111"]) if chan in ("CARD_POS", "CARD_ECOM", "UPI_LITE") or (chan == "UPI" and dirn == "DR" and R.random() < 0.6) else None
        txns.append([tid, info["tenant"], aid_, ts(when), d(when.date()), chan, dirn, round(amt, 2), cpn if chan not in ("CASH", "ATM") else None, cref,
                     R.choice(BANKS_CP) if chan in ("UPI", "IMPS", "NEFT", "RTGS") else None, f"SYN{when.strftime('%y%m%d')}{tid:09d}" if chan in ("UPI", "IMPS", "NEFT", "RTGS", "UPI_LITE") else None,
                     mcc, fake.city() if chan in ("CARD_POS", "ATM", "CASH") else None, f"DEV-{R.randint(10**6, 10**7)}" if chan in ("UPI", "UPI_LITE", "IMPS", "CARD_ECOM") else None,
                     intl, status, reason, info["bal"] if status == "success" else None, narr])
        return tid

    start = dt.date(2025, 7, 1)
    for aid_, info in acc_info.items():
        if info["type"] in ("term_deposit", "recurring_deposit") or info["status"] == "closed":
            n = R.randint(0, 2)
        else:
            n = R.randint(4, 22)
        a0 = max(start, info["opened"])
        for _ in range(n):
            when = rts(a0, dt.date(2026, 12, 26))
            chan = R.choices(["UPI", "UPI_LITE", "IMPS", "NEFT", "RTGS", "CASH", "CARD_POS", "CARD_ECOM", "ATM", "CHEQUE", "NACH", "AEPS"], [42, 6, 8, 7, 1, 7, 9, 6, 6, 2, 4, 2])[0]
            dirn = "DR" if chan in ("UPI_LITE", "CARD_POS", "CARD_ECOM", "ATM", "NACH") else R.choice(["CR", "DR"])
            amt = {"UPI": R.choice([R.uniform(10, 2500), R.uniform(100, 20000), R.uniform(1000, 95000)]), "UPI_LITE": R.uniform(10, 950), "IMPS": R.uniform(500, 180000),
                   "NEFT": R.uniform(1000, 450000), "RTGS": R.uniform(200000, 3000000), "CASH": R.uniform(500, 180000), "CARD_POS": R.uniform(50, 30000), "CARD_ECOM": R.uniform(99, 45000),
                   "ATM": R.choice([500, 1000, 2000, 5000, 10000]), "CHEQUE": R.uniform(1000, 250000), "NACH": R.uniform(500, 40000), "AEPS": R.uniform(100, 10000)}[chan]
            status, reason = "success", None
            x = R.random()
            if x < 0.025:
                status, reason = "failed", R.choice(["Beneficiary bank timeout", "Insufficient balance", "Incorrect UPI PIN", "Debited, not credited - pending reversal"])
            elif x < 0.03:
                status, reason = "reversed", "Auto-reversal after failure"
            add_txn(aid_, when, chan, dirn, amt, status, reason=reason, intl=(chan == "CARD_ECOM" and R.random() < 0.05))
    # planted: large UPI/IMPS credits into accounts linked to digital loans
    for aid_ in big_credit_accs:
        band = R.choice(["2to5", "2to5", "above5", "cum"])
        when = rts(dt.date(2025, 10, 1), dt.date(2026, 12, 20))
        if band == "2to5":
            plants.append(("DL_SINGLE_2L", aid_, add_txn(aid_, when, R.choice(["UPI", "IMPS"]), "CR", round(R.uniform(200500, 499000), -2), narr="Credit from unrelated sender")))
        elif band == "above5":
            plants.append(("DL_SINGLE_5L", aid_, add_txn(aid_, when, "IMPS", "CR", round(R.uniform(510000, 1450000), -2), narr="Large credit after loan disbursal")))
        else:
            ids = []
            for j in range(R.randint(6, 12)):
                ids.append(add_txn(aid_, when + dt.timedelta(days=R.randint(0, 28), hours=R.randint(0, 9)), "UPI", "CR", round(R.uniform(90000, 99999), -1), narr="Multiple credits from different VPAs"))
            plants.append(("DL_CUM_30D", aid_, ids[-1]))
    # planted: cash deposits for CTR
    for aid_ in cash_accs:
        when = rts(dt.date(2025, 8, 1), dt.date(2026, 12, 15))
        if R.random() < 0.5:
            plants.append(("CTR_SINGLE", aid_, add_txn(aid_, when, "CASH", "CR", round(R.uniform(1000500, 2500000), -2), narr="Cash deposit at branch")))
        else:
            ids = [add_txn(aid_, when + dt.timedelta(days=j * R.randint(2, 6)), "CASH", "CR", round(R.uniform(250000, 480000), -2), narr="Cash deposit at branch") for j in range(R.randint(3, 4))]
            plants.append(("CTR_CONNECTED", aid_, ids[-1]))
    # planted anomalies: UPI Lite above per-transaction limit, new-device burst
    lite_accs = R.sample([a for a, v in acc_info.items() if v["status"] == "active" and v["type"] == "savings"], 15)
    for aid_ in lite_accs:
        plants.append(("UPI_LITE_LIMIT", aid_, add_txn(aid_, rts(dt.date(2026, 3, 1), dt.date(2026, 12, 20)), "UPI_LITE", "DR", round(R.uniform(1100, 1999), 0), narr="UPI Lite payment above limit (data anomaly)")))
    for aid_ in R.sample(list(acc_info), 20):
        when = rts(dt.date(2026, 6, 1), dt.date(2026, 12, 20))
        plants.append(("UPI_NEW_DEVICE", aid_, add_txn(aid_, when, "UPI", "DR", round(R.uniform(15000, 49000), -1), narr="First payment after device change")))
    for aid_, info in acc_info.items():
        accounts[aid_ - 1][15] = None
    last = {}
    for row in txns:
        last[row[2]] = max(last.get(row[2], ""), row[3])
    for row in accounts:
        row[15] = last.get(row[0])
        row[10] = acc_info[row[0]]["bal"]
    w.write("accounts", ["account_id", "tenant_id", "customer_id", "branch_id", "account_number", "account_type", "product_code", "currency", "opened_on", "status", "current_balance",
                         "avg_monthly_balance", "interest_rate", "is_bsbda", "has_nominee", "last_txn_at"], accounts)
    w.write("transactions", ["txn_id", "tenant_id", "account_id", "txn_ts", "value_date", "channel", "direction", "amount", "counterparty_name", "counterparty_ref", "counterparty_bank", "utr",
                             "mcc", "city", "device_id", "is_international", "status", "failure_reason", "balance_after", "narration"], txns)

    # cards
    cards = []
    cdid = 0
    for aid_, info in acc_info.items():
        t = next(x for x in TENANTS if x["tenant_id"] == info["tenant"])
        if info["type"] in ("savings", "current") and t["entity_type"] in ("SCB", "SFB", "UCB", "PB") and R.random() < 0.6:
            cdid += 1
            iss = rdate(info["opened"], min(AS_OF, info["opened"] + dt.timedelta(days=60)))
            cards.append([cdid, info["tenant"], info["cust"], aid_, "debit", R.choice(["RuPay", "RuPay", "Visa", "Mastercard"]), f"XXXX XXXX XXXX {R.randint(1000, 9999)}", R.randint(0, 4),
                          d(iss), d(dt.date(iss.year + 5, iss.month, 1)), d(iss + dt.timedelta(days=R.randint(1, 20))), None, None, None, R.random() < 0.2, True, "active", None, None, True])
        if t["entity_type"] in ("SCB", "SFB", "NBFC") and info["type"] in ("savings", "current") and R.random() < 0.22:
            cdid += 1
            iss = rdate(max(info["opened"], dt.date(2023, 1, 1)), dt.date(2026, 11, 30))
            status, req, clo, act = "active", None, None, iss + dt.timedelta(days=R.randint(1, 25))
            x = R.random()
            if x < 0.06:
                status, act = "not_activated", None
            elif x < 0.14:
                req = rdate(iss + dt.timedelta(days=60), min(AS_OF, iss + dt.timedelta(days=900)))
                lag = R.choice([2, 4, 6, 7, 9, 12, 15, 21])
                clo = req + dt.timedelta(days=lag)
                status = "closed" if clo <= AS_OF else "closure_requested"
                if clo > AS_OF:
                    clo = None
            elif x < 0.16:
                status = "blocked"
            lim = round(R.choice([25000, 50000, 75000, 100000, 150000, 300000, 500000]), 0)
            cards.append([cdid, info["tenant"], info["cust"], aid_, "credit", R.choice(["RuPay", "Visa", "Mastercard"]), f"XXXX XXXX XXXX {R.randint(1000, 9999)}", R.randint(0, 6),
                          d(iss), d(dt.date(iss.year + 4, iss.month, 1)), d(act), lim, round(lim * R.uniform(0, 0.9), 2) if status not in ("closed",) else 0, R.randint(1, 28),
                          R.random() < 0.3, R.random() < 0.9, status, d(req), d(clo), R.random() > 0.01])
    w.write("cards", ["card_id", "tenant_id", "customer_id", "account_id", "card_type", "network", "masked_pan", "token_count", "issued_on", "expiry_month", "activated_on", "credit_limit",
                      "outstanding", "billing_cycle_day", "international_enabled", "contactless_enabled", "status", "closure_requested_on", "closed_on", "consent_for_issue"], cards)

    # fraud alerts
    rules = {
        "DL_SINGLE_2L": ("DL-TM-SINGLE-2L", "Single UPI/IMPS credit above Rs 2,00,000 in digital loan account (rule effective 2027-04-01)", ref("DL", "single_credit", 3), "medium"),
        "DL_SINGLE_5L": ("DL-TM-SINGLE-5L", "Single UPI/IMPS credit above Rs 5,00,000 in digital loan account", ref("DL", "single_credit", 2), "high"),
        "DL_CUM_30D": ("DL-TM-CUM-30D", "Cumulative credits in 30 days above threshold in digital loan account", ref("DL", "cum_credit", 2), "high"),
        "CTR_SINGLE": ("KYC-CTR-10L", "Cash transaction above Rs 10,00,000 - include in CTR", ref("KYC", "ctr_cash", 2), "medium"),
        "CTR_CONNECTED": ("KYC-CTR-CONNECTED", "Integrally connected cash transactions above Rs 10,00,000 in a month", ref("KYC", "ctr_cash", 2), "medium"),
        "UPI_LITE_LIMIT": ("UPI-LITE-TXN-LIMIT", "UPI Lite transaction above per-transaction limit", ref("UPI", "lite_txn", 2), "low"),
        "UPI_NEW_DEVICE": ("UPI-NEW-DEVICE-24H", "Payment above new-user/new-device limit within 24 hours", ref("UPI", "new_user", 2), "high"),
    }
    alerts = []
    alid = 0
    for kind, aid_, txid in plants:
        if kind == "DL_SINGLE_2L" and R.random() < 0.6:
            continue  # rule not yet in force: most such credits have no alert yet
        alid += 1
        code, desc, rref, sev = rules[kind]
        info = acc_info[aid_]
        raised = dt.datetime.strptime(txns[txid - 1][3][:19], "%Y-%m-%d %H:%M:%S") + dt.timedelta(hours=R.randint(1, 30))
        status = R.choices(["open", "under_review", "closed_no_action", "escalated", "reported_fmr"], [25, 25, 35, 10, 5])[0]
        closed = raised + dt.timedelta(days=R.randint(1, 20)) if status in ("closed_no_action", "reported_fmr") else None
        loan = next((k for k, v in loan_info.items() if v["acc"] == aid_), None)
        assignee = R.choice(by_tenant_users[info["tenant"]].get("RISK_ANALYST", by_tenant_users[info["tenant"]]["COMPLIANCE_OFFICER"]))
        alerts.append([alid, info["tenant"], txid, aid_, info["cust"], loan, code, desc, rref, sev, ts(raised), status, assignee, ts(closed),
                       R.choice(["Credit from own account elsewhere - verified", "Sale proceeds of property - documents seen", "Salary arrears"]) if status == "closed_no_action" else None,
                       txns[txid - 1][7]])
    w.write("fraud_alerts", ["alert_id", "tenant_id", "txn_id", "account_id", "customer_id", "loan_id", "rule_code", "rule_description", "regulatory_ref", "severity", "raised_at", "status",
                             "assigned_to", "closed_at", "closure_reason", "amount_involved"], alerts)

    # regulatory reports
    rrows = []
    rid = 0
    for t in TENANTS:
        for (rtype, freq, due_days, rref) in [("CTR", "M", 15, ref("KYC", "ctr_due", 2)), ("STR", "M", 7, ref("KYC", "str_time", 2)), ("KYC-Q", "Q", 30, None), ("GR-Q", "Q", 21, None),
                                               ("CSI-1", "Q", 30, ref("CSITE", "incident", 2)), ("FMR-1", "Q", 14, ref("FRM", "fmr_days", 2))] + ([("DL-Q", "Q", 15, ref("DL", "single_credit", 3))] if t["entity_type"] != "PB" else []):
            periods = []
            if freq == "M":
                y, m = 2025, 7
                while dt.date(y, m, 1) < dt.date(2026, 12, 1):
                    s = dt.date(y, m, 1)
                    e = (dt.date(y + (m // 12), m % 12 + 1, 1) - dt.timedelta(days=1))
                    periods.append((s, e))
                    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
            else:
                for (s, e) in [(dt.date(2025, 7, 1), dt.date(2025, 9, 30)), (dt.date(2025, 10, 1), dt.date(2025, 12, 31)), (dt.date(2026, 1, 1), dt.date(2026, 3, 31)),
                               (dt.date(2026, 4, 1), dt.date(2026, 6, 30)), (dt.date(2026, 7, 1), dt.date(2026, 9, 30))]:
                    periods.append((s, e))
            for s, e in periods:
                if rtype == "DL-Q" and e < dt.date(2027, 6, 30):
                    continue  # DL-Q starts with quarter ending June 30, 2027
                rid += 1
                due = e + dt.timedelta(days=due_days)
                sub = due + dt.timedelta(days=R.choice([-5, -3, -1, 0, 0, 2, 6])) if due <= AS_OF else None
                st = "pending" if sub is None else ("submitted" if sub <= due else "submitted_late")
                if sub is None and due < AS_OF:
                    st = "overdue"
                rrows.append([rid, t["tenant_id"], rtype, d(s), d(e), d(due), d(sub), st, rref, R.randint(0, 400)])
    w.write("regulatory_reports", ["report_id", "tenant_id", "report_type", "period_start", "period_end", "due_date", "submitted_on", "status", "regulatory_ref", "record_count"], rrows)

    # complaints
    comps = []
    cpid = 0
    failed = [r_ for r_ in txns if r_[16] == "failed"]
    credit_cards = [c for c in cards if c[4] == "credit"]
    dig_loans = [k for k, v in loan_info.items() if v["chan"] in ("digital_own", "digital_lsp")]
    for i in range(900):
        cpid += 1
        cat_ = R.choices(["UPI / failed transaction", "ATM / debit card", "Credit card", "Digital lending app", "Loan recovery conduct", "KYC / account freeze", "Charges levied", "Mobile / internet banking"],
                         [25, 10, 12, 14, 8, 10, 12, 9])[0]
        txid = loanid = cardid = None
        if cat_ == "UPI / failed transaction" and failed:
            tr = R.choice(failed)
            txid, ten_id, cust = tr[0], tr[1], acc_info[tr[2]]["cust"]
            amt = tr[7]
        elif cat_ == "Credit card" and credit_cards:
            c = R.choice(credit_cards)
            cardid, ten_id, cust, amt = c[0], c[1], c[2], round(R.uniform(500, 40000), 2)
        elif cat_ in ("Digital lending app", "Loan recovery conduct") and dig_loans:
            loanid = R.choice(dig_loans)
            ten_id, cust, amt = loan_info[loanid]["tenant"], loan_info[loanid]["cust"], None
        else:
            aid_ = R.choice(list(acc_info))
            ten_id, cust, amt = acc_info[aid_]["tenant"], acc_info[aid_]["cust"], round(R.uniform(100, 20000), 2) if R.random() < 0.5 else None
        rec = rts(dt.date(2025, 7, 1), dt.date(2026, 12, 24))
        x = R.random()
        if x < 0.62:
            st_, res = "resolved", rec + dt.timedelta(days=R.choice([1, 2, 3, 5, 8, 12, 18, 25, 29, 34, 45]))
        elif x < 0.74:
            st_, res = "rejected", rec + dt.timedelta(days=R.randint(3, 25))
        elif x < 0.84:
            st_, res = "escalated_io", None
        elif x < 0.88:
            st_, res = "escalated_rbio", None
        else:
            st_, res = "open", None
        if res and res > dt.datetime(2026, 12, 27):
            st_, res = "open", None
        io = rec + dt.timedelta(days=R.randint(5, 25)) if st_ in ("escalated_io", "rejected") and R.random() < 0.8 else None
        comp = 0
        if cat_ == "UPI / failed transaction" and res and (res - rec).days > 1:
            comp = 100 * ((res - rec).days - 1)
        gro = by_tenant_users[ten_id].get("GRIEVANCE_OFFICER", by_tenant_users[ten_id]["COMPLIANCE_OFFICER"])
        comps.append([cpid, ten_id, cust, R.choice(["branch", "phone", "email", "app", "web", "cms_rbi"]), cat_, None, ts(rec), txid, loanid, cardid, amt, st_, ts(io), ts(res), comp,
                      R.choice(gro), f"Customer complaint regarding {cat_.lower()} (synthetic)"])
    w.write("complaints", ["complaint_id", "tenant_id", "customer_id", "channel", "category", "sub_category", "received_at", "related_txn_id", "related_loan_id", "related_card_id",
                           "amount_disputed", "status", "escalated_to_io_at", "resolved_at", "compensation_paid", "assigned_to", "description"], comps)

    # AA consents
    cons = []
    for t in TENANTS:
        for (cid_, *_rest) in R.sample(cust_by_tenant[t["tenant_id"]], min(110, len(cust_by_tenant[t["tenant_id"]]) // 4)):
            created = rts(dt.date(2025, 6, 1), dt.date(2026, 12, 20))
            exp = created + dt.timedelta(days=R.choice([30, 90, 180, 365]))
            rev = created + dt.timedelta(days=R.randint(1, 20)) if R.random() < 0.1 else None
            st_ = "revoked" if rev else ("expired" if exp < dt.datetime(2026, 12, 27) else "active")
            cons.append([f"CONSENT-SYN-{t['code']}-{len(cons) + 1:06d}", t["tenant_id"], cid_, f"user{cid_}@{R.choice(['aa-one', 'finvue', 'setuaa'])}.example", t["legal_name"],
                         R.choice(["Loan underwriting", "Account monitoring", "Wealth management advice", "Credit line renewal"]),
                         pg_array(R.sample(["DEPOSIT", "TERM_DEPOSIT", "RECURRING_DEPOSIT", "MUTUAL_FUNDS", "GST_GSTR1", "INSURANCE_POLICIES"], R.randint(1, 3))),
                         R.choice(["ONETIME", "DAILY", "MONTHLY"]), R.choice([0, 7, 30, 90]), ts(created), ts(exp), ts(rev), st_])
    w.write("aa_consents", ["consent_id", "tenant_id", "customer_id", "aa_handle", "fiu_name", "purpose", "fi_types", "frequency", "data_life_days", "created_at", "expires_at", "revoked_at", "status"], cons)

    # audit log
    audit = []
    acts = [("LOGIN", "session"), ("VIEW_CUSTOMER", "customer"), ("UPDATE_KYC", "customer"), ("SANCTION_LOAN", "loan"), ("CLOSE_ALERT", "fraud_alert"),
            ("EXPORT_REPORT", "regulatory_report"), ("RAG_QUERY", "rag_documents"), ("RAG_QUERY_DENIED", "rag_documents"), ("FREEZE_ACCOUNT", "account")]
    for i in range(1, 7001):
        u = R.choice(users)
        a, e = R.choice(acts)
        role = u[6]
        det = {"role": role}
        if a.startswith("RAG_QUERY"):
            topic = R.choice(topics)
            allowed = any(x[0] == u[1] and x[1] == role and x[2] == topic and x[4] for x in acl[:0]) if False else (ROLE_TOPICS[role] == "ALL" or topic in ROLE_TOPICS[role])
            a = "RAG_QUERY" if allowed else "RAG_QUERY_DENIED"
            det.update(topic=topic, retrieved=R.randint(3, 8) if allowed else 0)
        audit.append([i, u[1], u[0], a, e, str(R.randint(1, 9000)), ts(rts(dt.date(2026, 6, 1), dt.date(2026, 12, 26))),
                      R.choice(["192.0.2.", "198.51.100.", "203.0.113."]) + str(R.randint(1, 254)), json.dumps(det)])
    w.write("audit_log", ["audit_id", "tenant_id", "user_id", "action", "entity_type", "entity_id", "event_ts", "ip_address", "details"], audit)

    order = ["tenants", "roles", "rag_documents", "branches", "app_users", "tenant_document_acl", "customers", "kyc_documents", "accounts", "lending_service_providers",
             "loans", "loan_repayments", "cards", "transactions", "fraud_alerts", "regulatory_reports", "complaints", "aa_consents", "audit_log"]
    with open(os.path.join(ROOT, "sql", "load.sql"), "w") as f:
        f.write("-- Generated by scripts/gen_sql.py. Loads the synthetic seed CSVs into the bank schema.\n"
                "-- Run from the sql/ folder:  psql -v ON_ERROR_STOP=1 -d <db> -f schema.sql -f load.sql\n"
                "SET search_path = bank, public;\nBEGIN;\nSET CONSTRAINTS ALL DEFERRED;\n")
        for tb in order:
            with open(os.path.join(OUT, f"{tb}.csv")) as c:
                cols = c.readline().strip()
            f.write(f"\\copy {tb} ({cols}) FROM 'data/{tb}.csv' CSV HEADER\n")
        f.write("COMMIT;\nANALYZE;\n")
    with open(os.path.join(OUT, "_row_counts.json"), "w") as f:
        json.dump(w.counts, f, indent=2)
    print(json.dumps(w.counts, indent=1))


if __name__ == "__main__":
    main()
