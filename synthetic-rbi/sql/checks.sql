-- Sanity checks and example queries (run after load.sql).
SET search_path = bank, public;
\echo '== row counts'
SELECT 'customers' t, count(*) FROM customers UNION ALL SELECT 'accounts', count(*) FROM accounts
UNION ALL SELECT 'loans', count(*) FROM loans UNION ALL SELECT 'transactions', count(*) FROM transactions
UNION ALL SELECT 'fraud_alerts', count(*) FROM fraud_alerts UNION ALL SELECT 'complaints', count(*) FROM complaints
UNION ALL SELECT 'rag_documents', count(*) FROM rag_documents;
\echo '== digital-loan UPI/IMPS credits: flagged now (> Rs 5 lakh) vs from 2027-04-01 (> Rs 2 lakh)'
SELECT tn.code, count(*) FILTER (WHERE flag_rule_in_force) AS flag_now, count(*) FILTER (WHERE flag_rule_from_2027_04_01) AS flag_from_apr_2027
FROM v_digital_loan_large_credits v JOIN tenants tn USING (tenant_id) GROUP BY tn.code ORDER BY tn.code;
\echo '== high-risk customers with KYC overdue (18-month interval)'
SELECT tn.code, count(*) FROM v_kyc_overdue v JOIN tenants tn USING (tenant_id) WHERE risk_category = 'high' GROUP BY tn.code ORDER BY tn.code;
\echo '== cash CTR candidates (monthly cash credits > Rs 10 lakh)'
SELECT count(*) AS accounts_months FROM v_cash_ctr_candidates;
\echo '== credit cards closed later than 7 days after request'
SELECT count(*) FROM cards WHERE card_type = 'credit' AND closed_on - closure_requested_on > 7;
\echo '== documents in force per topic'
SELECT topic, string_agg(ref_no, ', ' ORDER BY issue_date) FROM rag_documents WHERE status IN ('in_force','issued_not_yet_effective') GROUP BY topic ORDER BY topic;
\echo '== RLS: as app_reader with app.tenant_id = 3, customers visible'
SET ROLE app_reader;
SET app.tenant_id = '3';
SELECT tenant_id, count(*) FROM customers GROUP BY tenant_id;
RESET ROLE;
