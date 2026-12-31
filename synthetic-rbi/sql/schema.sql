-- Synthetic multi-tenant banking schema for RAG + SQL testing (PostgreSQL 14+).
-- All data loaded into this schema is fictional. Names, PAN/Aadhaar values (masked),
-- phone numbers (+91 55xxx..., an unused prefix), emails (example.com/example.in),
-- IFSC-like codes (containing 'SYN') and IP addresses (documentation ranges) are fake.

DROP SCHEMA IF EXISTS bank CASCADE;
CREATE SCHEMA bank;
SET search_path = bank, public;

-- ---------------------------------------------------------------- reference / global
CREATE TABLE tenants (
    tenant_id        smallint PRIMARY KEY,
    code             text NOT NULL UNIQUE,
    legal_name       text NOT NULL,
    entity_type      text NOT NULL CHECK (entity_type IN ('SCB','SFB','UCB','NBFC','PB')),
    nbfc_layer       text CHECK (nbfc_layer IN ('BL','ML','UL')),
    licence_no       text NOT NULL,
    cin_synthetic    text,
    registered_city  text NOT NULL,
    state            text NOT NULL,
    onboarded_on     date NOT NULL,
    status           text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','offboarded')),
    data_region      text NOT NULL DEFAULT 'ap-south-1',
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE roles (
    role_code        text PRIMARY KEY,
    role_name        text NOT NULL,
    description      text NOT NULL,
    clearance_level  smallint NOT NULL CHECK (clearance_level BETWEEN 1 AND 5)
);

-- Corpus metadata for the synthetic RBI-style documents (shared by all tenants).
CREATE TABLE rag_documents (
    doc_id           text PRIMARY KEY,
    ref_no           text NOT NULL UNIQUE,
    dept_ref         text,
    title            text NOT NULL,
    doc_type         text NOT NULL,
    topic            text NOT NULL,
    issue_date       date NOT NULL,
    effective_date   date,
    status           text NOT NULL CHECK (status IN ('in_force','superseded','withdrawn','current','issued_not_yet_effective','draft_not_in_force','press_release')),
    supersedes       text[] NOT NULL DEFAULT '{}',
    superseded_by    text REFERENCES rag_documents(doc_id) DEFERRABLE INITIALLY DEFERRED,
    amends           text REFERENCES rag_documents(doc_id) DEFERRABLE INITIALLY DEFERRED,
    access_tier      text NOT NULL CHECK (access_tier IN ('general','restricted')),
    applies_to       text[] NOT NULL,
    pages            smallint NOT NULL,
    file_path        text NOT NULL
);
CREATE INDEX ON rag_documents (topic, status);

-- ---------------------------------------------------------------- tenant tables
CREATE TABLE branches (
    branch_id        integer PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    branch_code      text NOT NULL,
    ifsc_synthetic   text NOT NULL UNIQUE,
    name             text NOT NULL,
    city             text NOT NULL,
    district         text NOT NULL,
    state            text NOT NULL,
    pincode          char(6) NOT NULL,
    branch_type      text NOT NULL CHECK (branch_type IN ('metro','urban','semi-urban','rural','digital')),
    opened_on        date NOT NULL,
    is_active        boolean NOT NULL DEFAULT true,
    UNIQUE (tenant_id, branch_code)
);

CREATE TABLE app_users (
    user_id          integer PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    branch_id        integer REFERENCES branches,
    employee_code    text NOT NULL,
    full_name        text NOT NULL,
    email            text NOT NULL,
    role_code        text NOT NULL REFERENCES roles,
    department       text NOT NULL,
    is_active        boolean NOT NULL DEFAULT true,
    joined_on        date NOT NULL,
    last_login_at    timestamptz,
    UNIQUE (tenant_id, employee_code)
);

-- Which roles of which tenant may retrieve which document topics (permission-aware RAG).
CREATE TABLE tenant_document_acl (
    tenant_id        smallint NOT NULL REFERENCES tenants,
    role_code        text NOT NULL REFERENCES roles,
    topic            text NOT NULL,
    access_tier      text NOT NULL,
    can_read         boolean NOT NULL,
    PRIMARY KEY (tenant_id, role_code, topic)
);

CREATE TABLE customers (
    customer_id      bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    home_branch_id   integer NOT NULL REFERENCES branches,
    customer_type    text NOT NULL CHECK (customer_type IN ('individual','sole_proprietor','partnership','company','trust')),
    full_name        text NOT NULL,
    gender           char(1) CHECK (gender IN ('M','F','O')),
    date_of_birth    date,
    pan_masked       text,
    pan_token        text UNIQUE,
    aadhaar_masked   text,
    ckyc_id_synthetic text,
    mobile_synthetic text NOT NULL,
    email            text,
    address_line     text NOT NULL,
    city             text NOT NULL,
    district         text NOT NULL,
    state            text NOT NULL,
    pincode          char(6) NOT NULL,
    occupation       text,
    annual_income    numeric(14,2) CHECK (annual_income >= 0),
    risk_category    text NOT NULL CHECK (risk_category IN ('low','medium','high')),
    pep_flag         boolean NOT NULL DEFAULT false,
    kyc_status       text NOT NULL CHECK (kyc_status IN ('full','minimum','pending_update','partially_frozen')),
    kyc_mode         text NOT NULL CHECK (kyc_mode IN ('in_person','v_cip','otp_ekyc','ckyc','digilocker')),
    kyc_last_updated date NOT NULL,
    customer_since   date NOT NULL,
    is_nri           boolean NOT NULL DEFAULT false,
    status           text NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive','closed','deceased')),
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON customers (tenant_id, risk_category, kyc_last_updated);

CREATE TABLE kyc_documents (
    kyc_doc_id       bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    customer_id      bigint NOT NULL REFERENCES customers,
    doc_type         text NOT NULL CHECK (doc_type IN ('PAN','AADHAAR_OFFLINE_XML','PASSPORT','VOTER_ID','DRIVING_LICENCE','NREGA_JOB_CARD','GST_CERTIFICATE','INCORPORATION_CERT','FORM_60')),
    doc_number_masked text NOT NULL,
    verification_mode text NOT NULL,
    verified_by      integer REFERENCES app_users,
    verified_at      timestamptz NOT NULL,
    expiry_date      date,
    status           text NOT NULL CHECK (status IN ('verified','expired','rejected','pending'))
);
CREATE INDEX ON kyc_documents (tenant_id, customer_id);

CREATE TABLE accounts (
    account_id       bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    customer_id      bigint NOT NULL REFERENCES customers,
    branch_id        integer NOT NULL REFERENCES branches,
    account_number   text NOT NULL,
    account_type     text NOT NULL CHECK (account_type IN ('savings','current','term_deposit','recurring_deposit','ppi_wallet')),
    product_code     text NOT NULL,
    currency         char(3) NOT NULL DEFAULT 'INR',
    opened_on        date NOT NULL,
    status           text NOT NULL CHECK (status IN ('active','dormant','frozen','closed')),
    current_balance  numeric(16,2) NOT NULL,
    avg_monthly_balance numeric(16,2),
    interest_rate    numeric(5,2),
    is_bsbda         boolean NOT NULL DEFAULT false,
    has_nominee      boolean NOT NULL DEFAULT false,
    last_txn_at      timestamptz,
    UNIQUE (tenant_id, account_number)
);
CREATE INDEX ON accounts (tenant_id, customer_id);

CREATE TABLE lending_service_providers (
    lsp_id           integer PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    name             text NOT NULL,
    dla_name         text NOT NULL,
    website          text NOT NULL,
    grievance_officer text NOT NULL,
    grievance_email  text NOT NULL,
    data_stored_in_india boolean NOT NULL,
    dlg_cover_pct    numeric(4,2) CHECK (dlg_cover_pct BETWEEN 0 AND 100),
    onboarded_on     date NOT NULL,
    status           text NOT NULL CHECK (status IN ('active','suspended','terminated'))
);

CREATE TABLE loans (
    loan_id          bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    customer_id      bigint NOT NULL REFERENCES customers,
    branch_id        integer NOT NULL REFERENCES branches,
    repayment_account_id bigint REFERENCES accounts,
    lsp_id           integer REFERENCES lending_service_providers,
    product          text NOT NULL CHECK (product IN ('personal','gold','msme','home','vehicle','education','bnpl','credit_line','kcc')),
    channel          text NOT NULL CHECK (channel IN ('branch','digital_own','digital_lsp','co_lending')),
    sanctioned_amount numeric(16,2) NOT NULL CHECK (sanctioned_amount > 0),
    disbursed_amount numeric(16,2) NOT NULL CHECK (disbursed_amount >= 0),
    interest_rate    numeric(5,2) NOT NULL,
    apr              numeric(5,2),
    rate_type        text NOT NULL CHECK (rate_type IN ('fixed','floating_eblr','floating_mclr')),
    spread_bps       integer,
    tenure_months    smallint NOT NULL,
    sanction_date    date NOT NULL,
    disbursal_date   date,
    cooling_off_days smallint,
    kfs_issued       boolean NOT NULL,
    kfs_issued_at    timestamptz,
    emi              numeric(14,2),
    outstanding_principal numeric(16,2) NOT NULL,
    dpd              integer NOT NULL DEFAULT 0,
    asset_class      text NOT NULL CHECK (asset_class IN ('standard','SMA-0','SMA-1','SMA-2','NPA')),
    psl_category     text,
    co_lender_tenant_id smallint REFERENCES tenants,
    co_lender_share_pct numeric(5,2),
    status           text NOT NULL CHECK (status IN ('active','closed','prepaid_in_cooling_off','written_off')),
    closed_on        date,
    documents_released_on date,
    CHECK (co_lender_tenant_id IS NULL OR co_lender_tenant_id <> tenant_id),
    CHECK (channel <> 'digital_lsp' OR lsp_id IS NOT NULL)
);
CREATE INDEX ON loans (tenant_id, channel, status);
CREATE INDEX ON loans (repayment_account_id);

CREATE TABLE loan_repayments (
    repayment_id     bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    loan_id          bigint NOT NULL REFERENCES loans,
    due_date         date NOT NULL,
    paid_on          date,
    amount_due       numeric(14,2) NOT NULL,
    amount_paid      numeric(14,2) NOT NULL DEFAULT 0,
    mode             text CHECK (mode IN ('NACH','UPI','IMPS','NEFT','CASH','CHEQUE')),
    payer_is_third_party boolean NOT NULL DEFAULT false,
    payer_account_masked text
);
CREATE INDEX ON loan_repayments (tenant_id, loan_id);

CREATE TABLE cards (
    card_id          bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    customer_id      bigint NOT NULL REFERENCES customers,
    account_id       bigint REFERENCES accounts,
    card_type        text NOT NULL CHECK (card_type IN ('debit','credit','prepaid')),
    network          text NOT NULL CHECK (network IN ('RuPay','Visa','Mastercard')),
    masked_pan       text NOT NULL,
    token_count      smallint NOT NULL DEFAULT 0,
    issued_on        date NOT NULL,
    expiry_month     date NOT NULL,
    activated_on     date,
    credit_limit     numeric(14,2),
    outstanding      numeric(14,2),
    billing_cycle_day smallint CHECK (billing_cycle_day BETWEEN 1 AND 28),
    international_enabled boolean NOT NULL DEFAULT false,
    contactless_enabled boolean NOT NULL DEFAULT true,
    status           text NOT NULL CHECK (status IN ('active','not_activated','blocked','closure_requested','closed')),
    closure_requested_on date,
    closed_on        date,
    consent_for_issue boolean NOT NULL DEFAULT true
);
CREATE INDEX ON cards (tenant_id, card_type, status);

CREATE TABLE transactions (
    txn_id           bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    account_id       bigint NOT NULL REFERENCES accounts,
    txn_ts           timestamptz NOT NULL,
    value_date       date NOT NULL,
    channel          text NOT NULL CHECK (channel IN ('UPI','UPI_LITE','IMPS','NEFT','RTGS','CASH','CARD_POS','CARD_ECOM','ATM','CHEQUE','AEPS','NACH')),
    direction        char(2) NOT NULL CHECK (direction IN ('CR','DR')),
    amount           numeric(16,2) NOT NULL CHECK (amount > 0),
    counterparty_name text,
    counterparty_ref text,
    counterparty_bank text,
    utr              text,
    mcc              char(4),
    city             text,
    device_id        text,
    is_international boolean NOT NULL DEFAULT false,
    status           text NOT NULL CHECK (status IN ('success','failed','reversed')),
    failure_reason   text,
    balance_after    numeric(16,2),
    narration        text
);
CREATE INDEX ON transactions (tenant_id, account_id, txn_ts);
CREATE INDEX ON transactions (tenant_id, channel, direction, amount);

CREATE TABLE fraud_alerts (
    alert_id         bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    txn_id           bigint REFERENCES transactions,
    account_id       bigint REFERENCES accounts,
    customer_id      bigint REFERENCES customers,
    loan_id          bigint REFERENCES loans,
    rule_code        text NOT NULL,
    rule_description text NOT NULL,
    regulatory_ref   text,
    severity         text NOT NULL CHECK (severity IN ('low','medium','high','critical')),
    raised_at        timestamptz NOT NULL,
    status           text NOT NULL CHECK (status IN ('open','under_review','closed_no_action','escalated','reported_fmr')),
    assigned_to      integer REFERENCES app_users,
    closed_at        timestamptz,
    closure_reason   text,
    amount_involved  numeric(16,2)
);
CREATE INDEX ON fraud_alerts (tenant_id, status, rule_code);

CREATE TABLE regulatory_reports (
    report_id        bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    report_type      text NOT NULL,
    period_start     date NOT NULL,
    period_end       date NOT NULL,
    due_date         date NOT NULL,
    submitted_on     date,
    status           text NOT NULL CHECK (status IN ('submitted','submitted_late','pending','overdue')),
    regulatory_ref   text,
    record_count     integer
);

CREATE TABLE complaints (
    complaint_id     bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    customer_id      bigint NOT NULL REFERENCES customers,
    channel          text NOT NULL CHECK (channel IN ('branch','phone','email','app','web','cms_rbi')),
    category         text NOT NULL,
    sub_category     text,
    received_at      timestamptz NOT NULL,
    related_txn_id   bigint REFERENCES transactions,
    related_loan_id  bigint REFERENCES loans,
    related_card_id  bigint REFERENCES cards,
    amount_disputed  numeric(14,2),
    status           text NOT NULL CHECK (status IN ('open','resolved','rejected','escalated_io','escalated_rbio')),
    escalated_to_io_at timestamptz,
    resolved_at      timestamptz,
    compensation_paid numeric(12,2) NOT NULL DEFAULT 0,
    assigned_to      integer REFERENCES app_users,
    description      text
);
CREATE INDEX ON complaints (tenant_id, status, received_at);

CREATE TABLE aa_consents (
    consent_id       text PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    customer_id      bigint NOT NULL REFERENCES customers,
    aa_handle        text NOT NULL,
    fiu_name         text NOT NULL,
    purpose          text NOT NULL,
    fi_types         text[] NOT NULL,
    frequency        text NOT NULL,
    data_life_days   integer NOT NULL,
    created_at       timestamptz NOT NULL,
    expires_at       timestamptz NOT NULL,
    revoked_at       timestamptz,
    status           text NOT NULL CHECK (status IN ('active','expired','revoked','paused'))
);

CREATE TABLE audit_log (
    audit_id         bigint PRIMARY KEY,
    tenant_id        smallint NOT NULL REFERENCES tenants,
    user_id          integer REFERENCES app_users,
    action           text NOT NULL,
    entity_type      text NOT NULL,
    entity_id        text,
    event_ts         timestamptz NOT NULL,
    ip_address       inet,
    details          jsonb
);
CREATE INDEX ON audit_log (tenant_id, event_ts);

-- ---------------------------------------------------------------- helper views
-- Thresholds below follow the synthetic corpus as of 2026-12-27 (see README).
CREATE VIEW v_digital_loan_large_credits WITH (security_invoker = true) AS
SELECT t.tenant_id, t.txn_id, t.account_id, l.loan_id, l.channel AS loan_channel, t.channel, t.amount, t.txn_ts,
       (t.amount > 500000) AS flag_rule_in_force,      -- DL Master Direction 2025: single UPI/IMPS credit > Rs 5,00,000
       (t.amount > 200000) AS flag_rule_from_2027_04_01 -- RBI/2026-27/SYN-147: > Rs 2,00,000 from April 1, 2027
FROM transactions t
JOIN loans l ON l.repayment_account_id = t.account_id AND l.tenant_id = t.tenant_id
WHERE l.channel IN ('digital_own','digital_lsp') AND t.channel IN ('UPI','IMPS') AND t.direction = 'CR' AND t.status = 'success';

CREATE VIEW v_kyc_overdue WITH (security_invoker = true) AS
SELECT c.tenant_id, c.customer_id, c.full_name, c.risk_category, c.kyc_last_updated,
       c.kyc_last_updated + CASE c.risk_category WHEN 'high' THEN interval '18 months'
                                                 WHEN 'medium' THEN interval '84 months'
                                                 ELSE interval '120 months' END AS kyc_due_on
FROM customers c
WHERE c.status = 'active'
  AND c.kyc_last_updated + CASE c.risk_category WHEN 'high' THEN interval '18 months'
                                                WHEN 'medium' THEN interval '84 months'
                                                ELSE interval '120 months' END < date '2026-12-27';

CREATE VIEW v_cash_ctr_candidates WITH (security_invoker = true) AS
SELECT tenant_id, account_id, date_trunc('month', txn_ts)::date AS month, sum(amount) AS cash_total, count(*) AS cash_txns
FROM transactions
WHERE channel = 'CASH' AND status = 'success'
GROUP BY tenant_id, account_id, date_trunc('month', txn_ts)
HAVING sum(amount) > 1000000;

CREATE VIEW v_complaints_past_tat WITH (security_invoker = true) AS
SELECT c.*, (coalesce(c.resolved_at, timestamptz '2026-12-27') - c.received_at) AS age
FROM complaints c
WHERE coalesce(c.resolved_at, timestamptz '2026-12-27') - c.received_at > interval '30 days';

-- ---------------------------------------------------------------- row level security
-- Applications set: SET app.tenant_id = '<id>'; then query as role app_reader.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['branches','app_users','tenant_document_acl','customers','kyc_documents','accounts',
                           'lending_service_providers','loans','loan_repayments','cards','transactions','fraud_alerts',
                           'regulatory_reports','complaints','aa_consents','audit_log']
  LOOP
    EXECUTE format('ALTER TABLE bank.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant_isolation ON bank.%I USING (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::smallint)', t);
  END LOOP;
END $$;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_reader') THEN
    CREATE ROLE app_reader NOLOGIN;
  END IF;
END $$;
GRANT USAGE ON SCHEMA bank TO app_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA bank TO app_reader;
