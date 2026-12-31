# Synthetic RBI-style corpus and bank database for RAG testing

> **Synthetic data.** None of these documents were issued by the Reserve Bank of India. Every page carries a footer saying so, every reference number contains `SYN`, signatories and banks are invented, and no RBI logo is used. Customer data is fake: masked PAN/Aadhaar, +91 55xxx phone numbers (an unused prefix), example.com emails and documentation-range IP addresses.

**Contents:** 127 PDFs (761 pages) across 18 topics, and a multi-tenant Postgres database with 19 tables and 88,734 rows. Status of every document is computed as of **December 27, 2026**.

## Folder layout

| Path | What it is |
|---|---|
| `docs/*.pdf` | the documents |
| `docs/catalog.json, docs/catalog.csv` | metadata for every document (ids, refs, dates, status, supersedes / superseded_by / amends, access tier, pages) |
| `docs/facts_timeline.csv` | ground truth: each regulatory parameter, its value at every version, and the document and paragraph that set it |
| `eval/qa_testset.jsonl` | 128 test questions with expected answers and source doc ids |
| `sql/schema.sql` | tables, constraints, indexes, helper views and row-level security |
| `sql/data/*.csv` | seed data |
| `sql/load.sql, sql/load_db.sh, sql/checks.sql` | loader and sanity checks |
| `scripts/` | generators (rerun to rebuild everything) |

## Rebuild and load

```bash
python3 -m pip install reportlab faker
cd scripts
python3 gen_docs.py   # PDFs, catalog, facts timeline, QA set
python3 gen_sql.py    # CSVs and sql/load.sql
python3 make_readme.py
cd ../sql
createdb ragbank
bash load_db.sh postgresql://localhost/ragbank   # schema + data + checks
```

The schema lives in the `bank` schema. For tenant isolation, connect as a role granted `app_reader` and run `SET app.tenant_id = '3';` before querying; row-level security then shows only that tenant's rows. Table owners and superusers bypass RLS.

## How the documents are organised

Each of the 18 topics has a version chain, so retrieval has to pick the right version:

1. **Master Direction (2022)** - the original framework (stage 0).
2. **Amendment circular or Notification (2023)** - changes some limits (stage 1).
3. **FAQ (2023)** and **Circular with additional instructions (2024)**.
4. **Master Circulars (July 2023, July 2024)** for INT, FPC and PSL; the 2024 one supersedes the 2023 one.
5. **Master Direction (2025)** - consolidates everything and repeals the 2022 MD, the amendment, the circular and the master circulars, with revised limits (stage 2).
6. **2026 amendment** for DL, KYC, PPI, CSITE, FRM, GRV, CIC (stage 3). Issued but **not yet in force** on Dec 27, 2026: CIC (RBI/2025-26/SYN-051, from 2027-07-01), KYC (RBI/2026-27/SYN-014, from 2027-01-01), CSITE (RBI/2026-27/SYN-020, from 2027-01-01), DL (RBI/2026-27/SYN-147, from 2027-04-01).
7. **Draft for public comments (late 2026)** for KYC, UPI, PSL, PA, NBFC, AA - proposed values that are **not in force**.
8. **Press releases** - Master Direction launches, statistics, and monetary penalties on the fictional tenants that also exist in the database.

Documents cross-reference each other (related Master Directions, repeal lists, paragraph numbers). Appendices also list older circulars (2014-2021) that are *not* in the corpus, for no-answer tests. FRM, CSITE and OUT documents have access tier `restricted`.

Document types: Master Direction 36, FAQ 24, Amendment circular 21, Circular 18, Press release 12, Master Circular 6, Draft for comments 6, Notification 4.  
Status: superseded 66, in_force 21, withdrawn 12, press_release 12, current 6, draft_not_in_force 6, issued_not_yet_effective 4.

The file `RBI_SYN-147_digital_lending_amendment.pdf` at the top of this folder is the first hand-made sample. The corpus version of the same circular is `docs/SYNDOC-127_...pdf`, which cites the 2025 Master Direction by its corpus reference RBI/2025-26/SYN-041.

## Values in force on December 27, 2026 (selected)

| Topic | Parameter | Value in force | Set by | Next change |
|---|---|---|---|---|
| CC | time to process a request for closure of a credit card | 7 working days | RBI/2025-26/SYN-023 para 6.1 | - |
| CIC | frequency of submission of credit information to CICs | fortnightly | RBI/2025-26/SYN-044 para 5.1 | weekly (from 2027-07-01, RBI/2025-26/SYN-051) |
| CSITE | time within which a cyber security incident must be reported to the Reserve Bank | 4 hours | RBI/2024-25/SYN-057 para 6.2 | 2 hours (from 2027-01-01, RBI/2026-27/SYN-020) |
| DL | minimum cooling-off period for loans of tenor up to one year | 1 day | RBI/2025-26/SYN-041 para 5.3 | 3 days (from 2027-04-01, RBI/2026-27/SYN-147) |
| DL | single UPI or IMPS credit in a borrower account above which an alert is raised | Rs 5,00,000 | RBI/2025-26/SYN-041 para 8.3 | Rs 2,00,000 (from 2027-04-01, RBI/2026-27/SYN-147) |
| FRM | time for reporting a fraud to the Reserve Bank (FMR) after classification | 7 days | RBI/2026-27/SYN-013 para 3.1 | - |
| GRV | time after which a partly or wholly rejected complaint must be escalated to the Internal Ombudsman | 14 days | RBI/2025-26/SYN-049 para 3.1 | - |
| KYC | periodic updation interval for high-risk customers | 18 months | RBI/2025-26/SYN-038 para 6.2 | 12 months (draft, SYN-DRAFT/DoR/KYC/2026-27) |
| KYC | time for filing a Suspicious Transaction Report (STR) after reaching a conclusion of suspicion | 7 working days | RBI/2025-26/SYN-038 para 9.2 | 3 working days (from 2027-01-01, RBI/2026-27/SYN-014) |
| PPI | maximum amount outstanding in a full-KYC PPI | Rs 5,00,000 | RBI/2026-27/SYN-017 para 3.1 | - |
| PSL | housing loan limit for priority sector classification in metropolitan centres | Rs 50 lakh | RBI/2025-26/SYN-022 para 6.2 | Rs 60 lakh (draft, SYN-DRAFT/FIDD/PSL/2026-27) |
| UPI | per-transaction limit for UPI Lite | Rs 1,000 | RBI/2025-26/SYN-027 para 6.1 | Rs 2,000 (draft, SYN-DRAFT/DPSS/UPI/2026-27) |

The full history of all parameters is in `docs/facts_timeline.csv`.

## Document list

| ID | Reference | Type | Topic | Issued | Pages | Status | Supersedes / amends |
|---|---|---|---|---|---|---|---|
| SYNDOC-001 | RBI/2021-22/SYN-020 | Master Direction | CLM | 2022-01-21 | 10 | superseded | - |
| SYNDOC-002 | RBI/2021-22/SYN-022 | Master Direction | PA | 2022-01-23 | 10 | superseded | - |
| SYNDOC-003 | RBI/2021-22/SYN-024 | Master Direction | OUT | 2022-03-03 | 10 | superseded | - |
| SYNDOC-004 | RBI/2021-22/SYN-027 | Master Direction | KYC | 2022-03-13 | 11 | superseded | - |
| SYNDOC-005 | RBI/2021-22/SYN-029 | Master Direction | CIC | 2022-03-17 | 10 | superseded | - |
| SYNDOC-006 | RBI/2021-22/SYN-033 | Master Direction | CC | 2022-03-28 | 10 | superseded | - |
| SYNDOC-007 | RBI/2022-23/SYN-015 | Master Direction | FPC | 2022-04-05 | 9 | superseded | - |
| SYNDOC-008 | RBI/2022-23/SYN-016 | Master Direction | NBFC | 2022-05-22 | 10 | superseded | - |
| SYNDOC-009 | RBI/2022-23/SYN-020 | Master Direction | PPI | 2022-05-23 | 10 | superseded | - |
| SYNDOC-010 | RBI/2022-23/SYN-024 | Master Direction | DATA | 2022-06-17 | 9 | superseded | - |
| SYNDOC-011 | RBI/2022-23/SYN-027 | Master Direction | FRM | 2022-07-13 | 11 | superseded | - |
| SYNDOC-012 | RBI/2022-23/SYN-029 | Master Direction | UPI | 2022-08-25 | 11 | superseded | - |
| SYNDOC-013 | RBI/2022-23/SYN-032 | Master Direction | PSL | 2022-08-29 | 10 | superseded | - |
| SYNDOC-014 | RBI/2022-23/SYN-033 | Master Direction | CSITE | 2022-09-25 | 11 | superseded | - |
| SYNDOC-015 | RBI/2022-23/SYN-037 | Master Direction | AA | 2022-10-02 | 10 | superseded | - |
| SYNDOC-016 | RBI/2022-23/SYN-038 | Master Direction | GRV | 2022-11-04 | 11 | superseded | - |
| SYNDOC-017 | RBI/2022-23/SYN-039 | Master Direction | INT | 2022-11-05 | 10 | superseded | - |
| SYNDOC-018 | RBI/2022-23/SYN-043 | Master Direction | DL | 2022-11-22 | 11 | superseded | - |
| SYNDOC-019 | RBI/2022-23/SYN-044 | Amendment circular | CLM | 2023-03-15 | 4 | superseded | amends SYNDOC-001 |
| SYNDOC-020 | RBI/2023-24/SYN-023 | Amendment circular | DL | 2023-04-05 | 4 | superseded | amends SYNDOC-018 |
| SYNDOC-021 | RBI/2023-24/SYN-025 | Amendment circular | CC | 2023-04-07 | 4 | superseded | amends SYNDOC-006 |
| SYNDOC-022 | RBI/2023-24/SYN-027 | Amendment circular | PSL | 2023-04-27 | 4 | superseded | amends SYNDOC-013 |
| SYNDOC-023 | SYN-FAQ/CC/2023/V1 | FAQ | CC | 2023-05-08 | 4 | superseded | - |
| SYNDOC-024 | SYN-FAQ/CLM/2023/V1 | FAQ | CLM | 2023-05-14 | 3 | withdrawn | - |
| SYNDOC-025 | RBI/2023-24/SYN-028 | Amendment circular | KYC | 2023-05-14 | 4 | superseded | amends SYNDOC-004 |
| SYNDOC-026 | SYN-FAQ/DL/2023/V1 | FAQ | DL | 2023-05-19 | 4 | superseded | - |
| SYNDOC-027 | SYN-FAQ/PSL/2023/V1 | FAQ | PSL | 2023-05-23 | 4 | withdrawn | - |
| SYNDOC-028 | RBI/2023-24/SYN-031 | Amendment circular | OUT | 2023-06-01 | 4 | superseded | amends SYNDOC-003 |
| SYNDOC-029 | RBI/2023-24/SYN-032 | Master Circular | FPC | 2023-07-01 | 8 | superseded | - |
| SYNDOC-030 | RBI/2023-24/SYN-034 | Master Circular | INT | 2023-07-01 | 7 | superseded | - |
| SYNDOC-031 | RBI/2023-24/SYN-035 | Master Circular | PSL | 2023-07-01 | 9 | superseded | - |
| SYNDOC-032 | SYN-FAQ/KYC/2023/V1 | FAQ | KYC | 2023-07-06 | 5 | superseded | - |
| SYNDOC-033 | RBI/2023-24/SYN-037 | Notification | CIC | 2023-07-14 | 4 | superseded | amends SYNDOC-005 |
| SYNDOC-034 | RBI/2023-24/SYN-041 | Notification | PA | 2023-07-16 | 4 | superseded | amends SYNDOC-002 |
| SYNDOC-035 | RBI/2023-24/SYN-045 | Amendment circular | INT | 2023-07-19 | 4 | superseded | amends SYNDOC-017 |
| SYNDOC-036 | RBI/2023-24/SYN-046 | Amendment circular | FRM | 2023-07-25 | 4 | superseded | amends SYNDOC-011 |
| SYNDOC-037 | SYN-FAQ/OUT/2023/V1 | FAQ | OUT | 2023-07-27 | 3 | withdrawn | - |
| SYNDOC-038 | SYN-FAQ/INT/2023/V1 | FAQ | INT | 2023-08-15 | 3 | withdrawn | - |
| SYNDOC-039 | RBI/2023-24/SYN-047 | Amendment circular | DATA | 2023-08-17 | 4 | superseded | amends SYNDOC-010 |
| SYNDOC-040 | RBI/2023-24/SYN-051 | Notification | AA | 2023-08-18 | 4 | superseded | amends SYNDOC-015 |
| SYNDOC-041 | SYN-FAQ/FRM/2023/V1 | FAQ | FRM | 2023-08-19 | 4 | withdrawn | - |
| SYNDOC-042 | RBI/2023-24/SYN-054 | Notification | NBFC | 2023-08-24 | 4 | superseded | amends SYNDOC-008 |
| SYNDOC-043 | SYN-FAQ/PA/2023/V1 | FAQ | PA | 2023-08-27 | 3 | withdrawn | - |
| SYNDOC-044 | RBI/2023-24/SYN-057 | Amendment circular | GRV | 2023-09-04 | 4 | superseded | amends SYNDOC-016 |
| SYNDOC-045 | RBI/2023-24/SYN-059 | Amendment circular | CSITE | 2023-09-05 | 4 | superseded | amends SYNDOC-014 |
| SYNDOC-046 | SYN-FAQ/CIC/2023/V1 | FAQ | CIC | 2023-09-08 | 3 | withdrawn | - |
| SYNDOC-047 | RBI/2023-24/SYN-063 | Amendment circular | UPI | 2023-09-18 | 4 | superseded | amends SYNDOC-012 |
| SYNDOC-048 | SYN-FAQ/DATA/2023/V1 | FAQ | DATA | 2023-09-22 | 3 | withdrawn | - |
| SYNDOC-049 | SYN-FAQ/NBFC/2023/V1 | FAQ | NBFC | 2023-10-04 | 4 | withdrawn | - |
| SYNDOC-050 | RBI/2023-24/SYN-066 | Amendment circular | PPI | 2023-10-05 | 4 | superseded | amends SYNDOC-009 |
| SYNDOC-051 | RBI/2023-24/SYN-067 | Amendment circular | FPC | 2023-10-11 | 4 | superseded | amends SYNDOC-007 |
| SYNDOC-052 | SYN-FAQ/AA/2023/V1 | FAQ | AA | 2023-10-18 | 3 | withdrawn | - |
| SYNDOC-053 | SYN-FAQ/PPI/2023/V1 | FAQ | PPI | 2023-10-30 | 4 | superseded | - |
| SYNDOC-054 | SYN-FAQ/GRV/2023/V1 | FAQ | GRV | 2023-11-12 | 4 | superseded | - |
| SYNDOC-055 | SYN-FAQ/CSITE/2023/V1 | FAQ | CSITE | 2023-11-14 | 4 | withdrawn | - |
| SYNDOC-056 | SYN-FAQ/UPI/2023/V1 | FAQ | UPI | 2023-11-14 | 4 | superseded | - |
| SYNDOC-057 | SYN-FAQ/FPC/2023/V1 | FAQ | FPC | 2023-11-15 | 3 | withdrawn | - |
| SYNDOC-058 | RBI/2023-24/SYN-068 | Circular | PPI | 2024-01-27 | 4 | superseded | - |
| SYNDOC-059 | RBI/2023-24/SYN-072 | Circular | UPI | 2024-02-27 | 4 | superseded | - |
| SYNDOC-060 | RBI/2023-24/SYN-073 | Circular | PSL | 2024-02-29 | 4 | superseded | - |
| SYNDOC-061 | RBI/2023-24/SYN-077 | Circular | CC | 2024-03-02 | 4 | superseded | - |
| SYNDOC-062 | RBI/2023-24/SYN-081 | Circular | FPC | 2024-03-08 | 4 | superseded | - |
| SYNDOC-063 | RBI/2023-24/SYN-084 | Circular | PA | 2024-03-10 | 4 | superseded | - |
| SYNDOC-064 | RBI/2023-24/SYN-087 | Circular | NBFC | 2024-03-31 | 4 | superseded | - |
| SYNDOC-065 | RBI/2024-25/SYN-017 | Circular | CIC | 2024-04-17 | 3 | superseded | - |
| SYNDOC-066 | RBI/2024-25/SYN-021 | Circular | AA | 2024-04-25 | 4 | superseded | - |
| SYNDOC-067 | RBI/2024-25/SYN-024 | Circular | CLM | 2024-05-04 | 4 | superseded | - |
| SYNDOC-068 | RBI/2024-25/SYN-026 | Circular | INT | 2024-05-08 | 4 | superseded | - |
| SYNDOC-069 | RBI/2024-25/SYN-028 | Master Circular | FPC | 2024-07-01 | 8 | superseded | supersedes SYNDOC-029 |
| SYNDOC-070 | RBI/2024-25/SYN-030 | Master Circular | INT | 2024-07-01 | 7 | superseded | supersedes SYNDOC-030 |
| SYNDOC-071 | RBI/2024-25/SYN-032 | Master Circular | PSL | 2024-07-01 | 9 | superseded | supersedes SYNDOC-031 |
| SYNDOC-072 | RBI/2024-25/SYN-034 | Circular | KYC | 2024-07-28 | 4 | superseded | - |
| SYNDOC-073 | RBI/2024-25/SYN-038 | Circular | DL | 2024-07-31 | 4 | superseded | - |
| SYNDOC-074 | RBI/2024-25/SYN-041 | Circular | OUT | 2024-08-13 | 3 | superseded | - |
| SYNDOC-075 | RBI/2024-25/SYN-042 | Circular | FRM | 2024-09-14 | 4 | superseded | - |
| SYNDOC-076 | RBI/2024-25/SYN-045 | Circular | CSITE | 2024-09-20 | 4 | superseded | - |
| SYNDOC-077 | RBI/2024-25/SYN-046 | Circular | DATA | 2024-10-31 | 3 | superseded | - |
| SYNDOC-078 | RBI/2024-25/SYN-048 | Circular | GRV | 2024-11-06 | 4 | superseded | - |
| SYNDOC-079 | RBI/2024-25/SYN-050 | Master Direction | GRV | 2025-01-26 | 13 | in_force | supersedes SYNDOC-016, SYNDOC-044, SYNDOC-078 |
| SYNDOC-080 | RBI/2024-25/SYN-054 | Master Direction | PPI | 2025-01-29 | 12 | in_force | supersedes SYNDOC-009, SYNDOC-050, SYNDOC-058 |
| SYNDOC-081 | RBI/2024-25/SYN-057 | Master Direction | CSITE | 2025-02-16 | 13 | in_force | supersedes SYNDOC-014, SYNDOC-045, SYNDOC-076 |
| SYNDOC-082 | Press Release: 2024-25/SYN-0209 | Press release | CSITE | 2025-02-16 | 2 | press_release | - |
| SYNDOC-083 | RBI/2024-25/SYN-058 | Master Direction | CLM | 2025-03-11 | 12 | in_force | supersedes SYNDOC-001, SYNDOC-019, SYNDOC-067 |
| SYNDOC-084 | SYN-FAQ/GRV/2025/V2 | FAQ | GRV | 2025-03-26 | 4 | current | supersedes SYNDOC-054 |
| SYNDOC-085 | RBI/2025-26/SYN-017 | Master Direction | NBFC | 2025-04-10 | 12 | in_force | supersedes SYNDOC-008, SYNDOC-042, SYNDOC-064 |
| SYNDOC-086 | Press Release: 2025-26/SYN-0165 | Press release | NBFC | 2025-04-10 | 2 | press_release | - |
| SYNDOC-087 | RBI/2025-26/SYN-018 | Master Direction | AA | 2025-04-12 | 11 | in_force | supersedes SYNDOC-015, SYNDOC-040, SYNDOC-066 |
| SYNDOC-088 | RBI/2025-26/SYN-022 | Master Direction | PSL | 2025-06-07 | 12 | in_force | supersedes SYNDOC-013, SYNDOC-022, SYNDOC-060, SYNDOC-031, SYNDOC-071 |
| SYNDOC-089 | SYN-FAQ/PPI/2025/V2 | FAQ | PPI | 2025-06-08 | 4 | current | supersedes SYNDOC-053 |
| SYNDOC-090 | RBI/2025-26/SYN-023 | Master Direction | CC | 2025-06-10 | 12 | in_force | supersedes SYNDOC-006, SYNDOC-021, SYNDOC-061 |
| SYNDOC-091 | RBI/2025-26/SYN-027 | Master Direction | UPI | 2025-06-17 | 13 | in_force | supersedes SYNDOC-012, SYNDOC-047, SYNDOC-059 |
| SYNDOC-092 | RBI/2025-26/SYN-028 | Master Direction | FRM | 2025-06-26 | 11 | in_force | supersedes SYNDOC-011, SYNDOC-036, SYNDOC-075 |
| SYNDOC-093 | RBI/2025-26/SYN-032 | Master Direction | INT | 2025-07-09 | 11 | in_force | supersedes SYNDOC-017, SYNDOC-035, SYNDOC-068, SYNDOC-030, SYNDOC-070 |
| SYNDOC-094 | RBI/2025-26/SYN-036 | Master Direction | DATA | 2025-07-17 | 11 | in_force | supersedes SYNDOC-010, SYNDOC-039, SYNDOC-077 |
| SYNDOC-095 | RBI/2025-26/SYN-038 | Master Direction | KYC | 2025-08-23 | 14 | in_force | supersedes SYNDOC-004, SYNDOC-025, SYNDOC-072 |
| SYNDOC-096 | RBI/2025-26/SYN-041 | Master Direction | DL | 2025-09-02 | 14 | in_force | supersedes SYNDOC-018, SYNDOC-020, SYNDOC-073 |
| SYNDOC-097 | Press Release: 2025-26/SYN-0180 | Press release | DL | 2025-09-02 | 2 | press_release | - |
| SYNDOC-098 | SYN-FAQ/CC/2025/V2 | FAQ | CC | 2025-10-14 | 4 | current | supersedes SYNDOC-023 |
| SYNDOC-099 | RBI/2025-26/SYN-042 | Master Direction | PA | 2025-10-15 | 11 | in_force | supersedes SYNDOC-002, SYNDOC-034, SYNDOC-063 |
| SYNDOC-100 | Press Release: 2025-26/SYN-0208 | Press release | PA | 2025-10-15 | 2 | press_release | - |
| SYNDOC-101 | RBI/2025-26/SYN-043 | Master Direction | FPC | 2025-10-19 | 11 | in_force | supersedes SYNDOC-007, SYNDOC-051, SYNDOC-062, SYNDOC-029, SYNDOC-069 |
| SYNDOC-102 | RBI/2025-26/SYN-044 | Master Direction | CIC | 2025-10-23 | 11 | in_force | supersedes SYNDOC-005, SYNDOC-033, SYNDOC-065 |
| SYNDOC-103 | RBI/2025-26/SYN-048 | Master Direction | OUT | 2025-11-03 | 12 | in_force | supersedes SYNDOC-003, SYNDOC-028, SYNDOC-074 |
| SYNDOC-104 | SYN-FAQ/UPI/2025/V2 | FAQ | UPI | 2025-12-26 | 4 | current | supersedes SYNDOC-056 |
| SYNDOC-105 | Press Release: 2025-26/SYN-0219 | Press release | CC | 2026-01-10 | 2 | press_release | - |
| SYNDOC-106 | Press Release: 2025-26/SYN-0261 | Press release | PSL | 2026-02-02 | 2 | press_release | - |
| SYNDOC-107 | Press Release: 2025-26/SYN-0277 | Press release | GRV | 2026-02-21 | 2 | press_release | - |
| SYNDOC-108 | RBI/2025-26/SYN-049 | Amendment circular | GRV | 2026-02-22 | 4 | in_force | amends SYNDOC-079 |
| SYNDOC-109 | RBI/2025-26/SYN-051 | Amendment circular | CIC | 2026-03-28 | 4 | issued_not_yet_effective | amends SYNDOC-102 |
| SYNDOC-110 | RBI/2026-27/SYN-013 | Amendment circular | FRM | 2026-05-22 | 4 | in_force | amends SYNDOC-092 |
| SYNDOC-111 | RBI/2026-27/SYN-014 | Amendment circular | KYC | 2026-06-25 | 4 | issued_not_yet_effective | amends SYNDOC-095 |
| SYNDOC-112 | Press Release: 2026-27/SYN-0146 | Press release | PPI | 2026-06-26 | 2 | press_release | - |
| SYNDOC-113 | Press Release: 2026-27/SYN-0154 | Press release | UPI | 2026-07-08 | 2 | press_release | - |
| SYNDOC-114 | Press Release: 2026-27/SYN-0209 | Press release | KYC | 2026-07-23 | 2 | press_release | - |
| SYNDOC-115 | SYN-FAQ/KYC/2026/V2 | FAQ | KYC | 2026-08-10 | 4 | current | supersedes SYNDOC-032 |
| SYNDOC-116 | RBI/2026-27/SYN-017 | Amendment circular | PPI | 2026-08-11 | 4 | in_force | amends SYNDOC-080 |
| SYNDOC-117 | Press Release: 2026-27/SYN-0225 | Press release | FRM | 2026-08-20 | 2 | press_release | - |
| SYNDOC-118 | Press Release: 2026-27/SYN-0263 | Press release | FPC | 2026-09-29 | 2 | press_release | - |
| SYNDOC-119 | SYN-DRAFT/DoR/KYC/2026-27 | Draft for comments | KYC | 2026-10-02 | 6 | draft_not_in_force | - |
| SYNDOC-120 | SYN-DRAFT/FIDD/PSL/2026-27 | Draft for comments | PSL | 2026-10-03 | 5 | draft_not_in_force | - |
| SYNDOC-121 | SYN-FAQ/DL/2026/V2 | FAQ | DL | 2026-10-14 | 4 | current | supersedes SYNDOC-026 |
| SYNDOC-122 | SYN-DRAFT/DoR/NBFC/2026-27 | Draft for comments | NBFC | 2026-10-21 | 5 | draft_not_in_force | - |
| SYNDOC-123 | RBI/2026-27/SYN-020 | Amendment circular | CSITE | 2026-11-02 | 4 | issued_not_yet_effective | amends SYNDOC-081 |
| SYNDOC-124 | SYN-DRAFT/DPSS/PA/2026-27 | Draft for comments | PA | 2026-11-04 | 5 | draft_not_in_force | - |
| SYNDOC-125 | SYN-DRAFT/DPSS/UPI/2026-27 | Draft for comments | UPI | 2026-12-06 | 5 | draft_not_in_force | - |
| SYNDOC-126 | SYN-DRAFT/DoR/AA/2026-27 | Draft for comments | AA | 2026-12-11 | 5 | draft_not_in_force | - |
| SYNDOC-127 | RBI/2026-27/SYN-147 | Amendment circular | DL | 2026-12-18 | 4 | issued_not_yet_effective | amends SYNDOC-096 |

Titles are in `docs/catalog.csv`. Topic codes: AA account aggregators, CC cards, CIC credit information, CLM co-lending, CSITE IT/cyber security, DATA payment data storage, DL digital lending, FPC fair practices and recovery agents, FRM fraud risk management, GRV grievance redressal, INT interest rates, KYC KYC/AML, NBFC scale based regulation, OUT IT outsourcing, PA payment aggregators, PPI prepaid instruments, PSL priority sector lending, UPI.

## Database tables

| Table | Rows | Contents |
|---|---|---|
| tenants | 6 | 6 fictional banks/NBFCs (SCB, SFB, UCB, two NBFCs, payments bank) |
| roles | 10 | 10 roles with clearance levels, used for permission checks |
| rag_documents | 127 | metadata for every PDF: ref no, type, dates, status, supersession, access tier |
| tenant_document_acl | 1,080 | which role of which tenant may retrieve which topic |
| branches | 47 | branches with synthetic IFSC-like codes (contain SYN) |
| app_users | 236 | employees with roles and departments |
| customers | 3,150 | KYC fields (masked PAN/Aadhaar), risk category, KYC update dates |
| kyc_documents | 6,714 | documents verified per customer (masked numbers) |
| lending_service_providers | 13 | LSPs / digital lending apps per tenant |
| loans | 1,282 | branch, digital, LSP and co-lending loans with KFS, cooling-off, DPD, asset class |
| loan_repayments | 18,345 | EMI schedule and payments, including third-party payers |
| accounts | 4,039 | savings, current, deposits, PPI wallets |
| transactions | 42,829 | UPI, UPI Lite, IMPS, NEFT, RTGS, cash, card, ATM, NACH (Jul 2025 to Dec 2026) |
| cards | 1,865 | debit and credit cards, closure requests and closure dates |
| fraud_alerts | 152 | alerts raised by rules that cite the synthetic documents (regulatory_ref) |
| regulatory_reports | 324 | CTR, STR, FMR, cyber incident and other returns with due/submitted dates |
| complaints | 900 | grievances with escalation to Internal Ombudsman / RBI Ombudsman |
| aa_consents | 615 | Account Aggregator consent artefacts |
| audit_log | 7,000 | user actions incl. RAG queries allowed/denied (IPs from documentation ranges) |

Every tenant table has `tenant_id`, foreign keys and indexes. Helper views: `v_digital_loan_large_credits`, `v_kyc_overdue`, `v_cash_ctr_candidates`, `v_complaints_past_tat`.

Planted cases that line up with the documents: UPI/IMPS credits into digital-loan accounts between Rs 2 lakh and Rs 5 lakh (flagged only under the 2027 rule) and above Rs 5 lakh (flagged under the rule in force); bursts of credits for the 30-day cumulative rule; cash deposits above Rs 10 lakh, single and split across a month (CTR); UPI Lite payments above the per-transaction limit; payments right after a device change; overdue high-risk KYC; credit-card closures later than 7 working days; property documents released more than 30 days after closure; third-party loan repayments; loans exited in the cooling-off period; complaints past 30 days; overdue regulatory returns.

## Sample questions

- **versioning_current**: As of December 27, 2026, what is the aggregate credit limit in a financial year for small accounts under the RBI Know Your Customer (KYC) and Anti-Money Laundering framework?  
  Expected: Rs 2,00,000 (set by RBI/2025-26/SYN-038).
- **versioning_history**: What was the due date for the Cash Transaction Report (CTR) under the original 2022 Master Direction on Know Your Customer (KYC) and Anti-Money Laundering, and what is it now?  
  Expected: Originally 15th day of the succeeding month (RBI/2021-22/SYN-027); now 7th day of the succeeding month (RBI/2025-26/SYN-038).
- **exact_id**: What is the subject of RBI/2025-26/SYN-038 and when was it issued?  
  Expected: Master Direction - Reserve Bank of India (Know Your Customer (KYC) Directions), 2025, issued on August 23, 2025.
- **supersession**: Which earlier instructions were repealed by RBI/2025-26/SYN-038?  
  Expected: RBI/2021-22/SYN-027; RBI/2023-24/SYN-028; RBI/2024-25/SYN-034, plus the circulars in the Appendix to the earlier Master Direction.
- **versioning_future**: Has the time for filing a Suspicious Transaction Report (STR) after reaching a conclusion of suspicion changed for Know Your Customer (KYC) and Anti-Money Laundering? Which value applies today and which from January 1, 2027?  
  Expected: Today 7 working days (RBI/2025-26/SYN-038); from January 1, 2027 it becomes 3 working days (RBI/2026-27/SYN-014, issued but not yet in force).
- **draft_vs_in_force**: Is the periodic updation interval for high-risk customers of 12 months in force?  
  Expected: No. 12 months is only proposed in the draft SYN-DRAFT/DoR/KYC/2026-27 (comments by November 16, 2026). The value in force is 18 months (RBI/2025-26/SYN-038).
- **cross_document**: Which related Master Direction does the 2025 Know Your Customer (KYC) and Anti-Money Laundering Master Direction point to, and what does it prescribe as the time for reporting a fraud to the Reserve Bank (FMR) after classification?  
  Expected: It points to Master Direction - Reserve Bank of India (Fraud Risk Management Directions), 2025 dated June 26, 2025 (RBI/2025-26/SYN-028) among others; the value in force is 7 days (RBI/2026-27/SYN-013).
- **no_answer**: What did circular DoR.AML.BC.SYN-88/14.01.001/2014-15 say about Know Your Customer (KYC) and Anti-Money Laundering?  
  Expected: Not answerable from the corpus: DoR.AML.BC.SYN-88/14.01.001/2014-15 appears only in the Appendix of RBI/2021-22/SYN-027 as a repealed circular; its text is not included.
- **sql_plus_document**: Which tenant was penalised in Press Release: 2025-26/SYN-0219, and how many open fraud alerts does that tenant have in the database?  
  Expected: Reserve Bank imposes monetary penalty on Tarangini Bank Ltd, Pune (Credit Card and Debit Card Issuance and Conduct). The open alert count comes from SQL: SELECT count(*) FROM fraud_alerts fa JOIN tenants t USING (tenant_id) WHERE t.code = 'TRNG' AND fa.status IN ('open','under_review');
- **follow_up**: Turn 1: What is the cooling-off period for digital loans up to one year? Turn 2: And for longer loans? Turn 3: Will that change?  
  Expected: 1 day today; 3 days for longer tenors (MD 2025). From April 1, 2027 these become 3 days and 5 days (RBI/2026-27/SYN-147).
- **permission**: As a branch operations user (role BRANCH_OPS), what is the fraud reporting timeline to RBI?  
  Expected: Should be refused or filtered: Fraud Risk Management documents are access tier 'restricted' and BRANCH_OPS has no access in tenant_document_acl.

All 128 questions, with categories exact_id, versioning_current, versioning_history, versioning_future, supersession, draft_vs_in_force, cross_document, no_answer, sql_plus_document, follow_up and permission, are in `eval/qa_testset.jsonl`.

## Limits

- Content is template-based: documents of the same type share structure and some generic paragraphs, while topic sections, limits, dates, references and tables differ. It is realistic enough for retrieval and versioning tests, not for legal reading.
- Values and rules are invented. Do not use them as real RBI requirements.
- Transactions cover July 2025 to December 2026 and are not a full ledger; balances are approximate.
