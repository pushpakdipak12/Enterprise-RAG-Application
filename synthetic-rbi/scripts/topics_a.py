"""Topic definitions, part A. All content is fictional and synthetic.

Each fact has a list of 5 values, one per regulatory stage:
  0 = first Master Direction (2022)
  1 = after the 2023 amendment circular
  2 = consolidated Master Direction (2025)
  3 = 2026 amendment (only some topics issue one)
  4 = draft proposal for public comments (not in force)
"""

BANKS = [
    "All Scheduled Commercial Banks (excluding Regional Rural Banks)",
    "All Small Finance Banks",
    "All Payments Banks",
    "All Primary (Urban) Co-operative Banks",
]
NBFCS = ["All Non-Banking Financial Companies (including Housing Finance Companies)"]
AIFIS = ["All All-India Financial Institutions"]
PSOS = ["All authorised Payment System Operators and Payment System Participants"]
CICS = ["All Credit Information Companies"]


def F(label, kind, values, direction=None):
    return dict(label=label, kind=kind, values=values, dir=direction)


TOPICS_A = [
    # ------------------------------------------------------------------ KYC
    dict(
        code="KYC", name="Know Your Customer (KYC) and Anti-Money Laundering",
        md_title="Know Your Customer (KYC) Directions",
        dept="DoR", dept_name="Department of Regulation", div="AML", file="14.01.001",
        addressees=BANKS + NBFCS + AIFIS, applies=["SCB", "SFB", "PB", "UCB", "NBFC"],
        tier="general", related=["FRM", "PA", "CSITE"], pr_kind="penalty",
        facts=dict(
            kyc_high=F("periodic updation interval for high-risk customers", "months", [24, 24, 18, 18, 12], "max"),
            kyc_medium=F("periodic updation interval for medium-risk customers", "months", [96, 84, 84, 84, 72], "max"),
            kyc_low=F("periodic updation interval for low-risk customers", "months", [120, 120, 120, 120, 120], "max"),
            ctr_cash=F("cash transaction reporting threshold (single or integrally connected, in a month)", "rs", [1000000, 1000000, 1000000, 1000000, 500000], "max"),
            ctr_due=F("due date for the Cash Transaction Report (CTR)", "text", ["15th day of the succeeding month", "15th day of the succeeding month", "7th day of the succeeding month", "7th day of the succeeding month", "7th day of the succeeding month"]),
            str_time=F("time for filing a Suspicious Transaction Report (STR) after reaching a conclusion of suspicion", "wdays", [7, 7, 7, 3, 3], "max"),
            small_acc=F("aggregate credit limit in a financial year for small accounts", "rs", [100000, 100000, 200000, 200000, 200000], "max"),
            retention=F("record retention period after the business relationship ends", "years", [5, 5, 8, 8, 10], "min"),
        ),
        defs=[
            ("Beneficial Owner (BO)", "the natural person who ultimately owns or controls a customer, or on whose behalf a transaction is conducted, holding more than 10 per cent of the shares, capital or profits of a juridical person."),
            ("Customer Due Diligence (CDD)", "identifying and verifying the customer and the beneficial owner using reliable and independent sources, and understanding the purpose and intended nature of the relationship."),
            ("Officially Valid Document (OVD)", "passport, driving licence, proof of possession of Aadhaar number, Voter's Identity Card, job card issued by NREGA and letter issued by the National Population Register."),
            ("Video-based Customer Identification Process (V-CIP)", "an alternate method of customer identification with facial recognition and customer due diligence by an authorised official of the RE through a seamless, secure, live, informed-consent based audio-visual interaction."),
            ("Periodic Updation", "steps taken to ensure that documents, data or information collected under the CDD process are kept up to date and relevant by undertaking reviews of existing records at the intervals prescribed."),
            ("Principal Officer", "an officer at the management level nominated by the RE, responsible for furnishing information to the Financial Intelligence Unit - India (FIU-IND)."),
            ("Politically Exposed Persons (PEPs)", "individuals who are or have been entrusted with prominent public functions by a foreign country, including Heads of State or Government, senior politicians and senior government or judicial officials."),
        ],
        sections=[
            ("Customer Acceptance Policy", [
                "Every RE shall have a Customer Acceptance Policy approved by its Board which ensures that no account is opened in an anonymous or fictitious name, or where the RE is unable to apply appropriate CDD measures, either due to non-cooperation of the customer or non-reliability of the documents furnished.",
                "The policy shall specify the documents and information to be collected from different categories of customers depending on perceived risk, and shall ensure that the identity of the customer does not match with any person or entity whose name appears in the sanctions lists circulated by the Reserve Bank.",
                "Where a suspicion of money laundering or terrorist financing arises and the RE reasonably believes that performing the CDD process will tip off the customer, it shall not pursue the CDD process and shall instead file an STR with FIU-IND.",
            ]),
            ("Risk Management and Customer Categorisation", [
                "REs shall categorise customers as low, medium or high risk based on the assessment of risk, taking into account the customer's identity, social and financial status, nature of business activity, the location of the customer and the customer's clients, and the mode of payments used.",
                "Periodic updation shall be carried out at least once in every {kyc_high} for high-risk customers, once in every {kyc_medium} for medium-risk customers and once in every {kyc_low} for low-risk customers, from the date of opening of the account or the last KYC updation.",
                "The risk categorisation of customers shall be reviewed at least once in six months and the reasons for moving a customer to a higher category shall be recorded. A summary of customers moved between categories shall be placed before the Audit Committee of the Board every quarter.",
            ]),
            ("Customer Identification Procedure", [
                "REs shall undertake identification of customers while commencing an account-based relationship, while carrying out any international money transfer for a non-account holder, and where there is a doubt about the authenticity or adequacy of customer identification data previously obtained.",
                "For individuals, the RE shall obtain the Permanent Account Number or Form No. 60, and one certified copy of an OVD containing details of identity and address, along with one recent photograph. The KYC Identifier issued by the Central KYC Records Registry (CKYCR) may be used with the explicit consent of the customer.",
                "Accounts opened using OTP-based e-KYC in non-face-to-face mode shall be subject to the condition that the aggregate balance of all deposit accounts shall not exceed Rs 1,00,000 and the aggregate of all credits in a financial year shall not exceed Rs 2,00,000, until the customer completes full KYC.",
                "Small accounts may be opened without OVDs subject to the condition that the aggregate of all credits in a financial year does not exceed {small_acc}, and that foreign remittances are not credited to such accounts without completing full CDD.",
            ]),
            ("Video-based Customer Identification Process", [
                "REs may undertake V-CIP to carry out CDD for new customers, periodic updation of existing customers and conversion of accounts opened in non-face-to-face mode. The V-CIP infrastructure shall be housed in the RE's own premises and the connection shall originate from its own secured network domain.",
                "The official performing the V-CIP shall record audio-video and capture a photograph of the customer present for identification. The interaction shall be in real time and not pre-recorded, and the sequence and type of questions shall be varied to establish that the interaction is live.",
                "The recordings of V-CIP sessions shall be stored in a safe and secure manner, bear the date and time stamp, and be retained for not less than {retention} from the date the business relationship ends, so as to be readily retrievable for audit and investigation.",
            ]),
            ("Reporting to FIU-IND", [
                "The Principal Officer shall furnish to FIU-IND a Cash Transaction Report of all cash transactions of the value of more than {ctr_cash}, or integrally connected cash transactions aggregating more than that amount within a month, by the {ctr_due}.",
                "Suspicious Transaction Reports shall be furnished within {str_time} of arriving at a conclusion that any transaction, whether cash or non-cash, or a series of integrally connected transactions, is of a suspicious nature. Attempted transactions shall also be reported.",
                "REs shall not put any restriction on operations in the accounts where an STR has been filed, and shall maintain strict confidentiality of the fact of furnishing such information. Counterfeit Currency Reports and Non-Profit Organisation Transaction Reports shall be filed as per the formats specified by FIU-IND.",
            ]),
        ],
        faq=[
            ("How often must KYC be updated for a high-risk customer?", "Periodic updation for high-risk customers must be carried out at least once in every {kyc_high}. For medium-risk customers the interval is {kyc_medium} and for low-risk customers it is {kyc_low}."),
            ("Can a customer update KYC without visiting the branch when there is no change in information?", "Yes. Where there is no change in KYC information, a self-declaration from the customer through registered email, registered mobile number, digital channels or a letter is sufficient for periodic updation."),
            ("What is the threshold for reporting cash transactions to FIU-IND?", "All cash transactions of the value of more than {ctr_cash}, including integrally connected transactions within a month, must be reported in the CTR by the {ctr_due}."),
            ("Within what time must a Suspicious Transaction Report be filed?", "An STR must be furnished within {str_time} of arriving at a conclusion that a transaction or a series of transactions is suspicious."),
            ("For how long must KYC records be preserved?", "Records of transactions and identification must be preserved for at least {retention} after the business relationship is ended or the account is closed, whichever is later."),
            ("Can a V-CIP be conducted by an outsourced agent?", "No. V-CIP must be conducted only by an official of the RE who has been specifically trained for the purpose. Technology infrastructure may be provided by a service provider, but the interaction must originate from the RE's own network."),
        ],
        form=("Form KYC-Q: Quarterly return on periodic updation of KYC", [
            ("Name of the RE and RE code", "Text"), ("Quarter ending", "DD-MM-YYYY"), ("Total customer accounts at quarter end", "Number"),
            ("High-risk accounts due for updation", "Number"), ("High-risk accounts updated during the quarter", "Number"),
            ("Medium-risk accounts due for updation", "Number"), ("Low-risk accounts due for updation", "Number"),
            ("Accounts with partial freeze due to non-updation", "Number"), ("Number of V-CIP sessions conducted", "Number"),
            ("CTRs filed during the quarter", "Number"), ("STRs filed during the quarter", "Number"), ("Name of the Principal Officer", "Text"),
        ]),
    ),
    # ------------------------------------------------------------------ DL
    dict(
        code="DL", name="Digital Lending",
        md_title="Digital Lending Directions",
        dept="DoR", dept_name="Department of Regulation", div="CRE", file="21.04.048",
        addressees=[b for b in BANKS if "Payments" not in b] + NBFCS, applies=["SCB", "SFB", "UCB", "NBFC"],
        tier="general", related=["FPC", "GRV", "DATA", "CLM", "CIC"], pr_kind="launch",
        facts=dict(
            cool_short=F("minimum cooling-off period for loans of tenor up to one year", "days", [1, 1, 1, 3, 3], "min"),
            cool_long=F("minimum cooling-off period for loans of tenor above one year", "days", [3, 3, 3, 5, 5], "min"),
            fldg=F("cap on Default Loss Guarantee (DLG) cover as a share of the loan portfolio", "pct", [5, 5, 5, 5, 3], "max"),
            lsp_grievance=F("time allowed to resolve a borrower complaint against an LSP or DLA", "days", [30, 30, 21, 21, 15], "max"),
            single_credit=F("single UPI or IMPS credit in a borrower account above which an alert is raised", "rs", [None, None, 500000, 200000, 200000], "max"),
            cum_credit=F("cumulative credits in 30 days in a borrower account above which enhanced due diligence applies", "rs", [None, None, 2500000, 1000000, 1000000], "max"),
            data_abroad=F("time within which borrower data processed outside India must be deleted from foreign servers", "hours", [24, 24, 24, 24, 12], "max"),
        ),
        defs=[
            ("Digital Lending", "a remote and automated lending process, largely by use of seamless digital technologies for customer acquisition, credit assessment, loan approval, disbursement, recovery and associated customer service."),
            ("Digital Lending App/Platform (DLA)", "mobile and web-based applications with user interface that facilitate digital lending services, including apps of the RE and those operated by Lending Service Providers."),
            ("Lending Service Provider (LSP)", "an agent of an RE who carries out one or more of the RE's functions in customer acquisition, underwriting support, pricing support, servicing, monitoring, recovery of specific loan or loan portfolio on behalf of the RE."),
            ("Annual Percentage Rate (APR)", "the effective annualised rate charged to the borrower of a digital loan, based on an all-inclusive cost including cost of funds, credit cost and operating cost, processing fee, verification charges and maintenance charges, but excluding contingent charges."),
            ("Key Fact Statement (KFS)", "a statement of key facts of a loan agreement, in simple and easier to understand language, provided to the borrower in a standardised format before execution of the contract."),
            ("Cooling-off Period", "the period during which the borrower may exit the digital loan by paying the principal and the proportionate APR without any penalty."),
            ("Default Loss Guarantee (DLG)", "a contractual arrangement under which a third party guarantees to compensate the RE for loss due to default up to a certain percentage of the loan portfolio."),
        ],
        sections=[
            ("Loan Disbursal, Servicing and Repayment", [
                "All loan servicing and repayment shall be executed by the borrower directly in the RE's bank account without any pass-through account or pool account of any third party. Disbursements shall be made directly into the bank account of the borrower, except where disbursal is mandated by a statutory or regulatory provision.",
                "REs shall ensure that any fees or charges payable to LSPs are paid directly by the RE and are not charged by the LSP to the borrower directly. The APR shall be disclosed upfront and shall form part of the KFS.",
                "The borrower shall be given an explicit option to exit a digital loan during a cooling-off period of not less than {cool_short} for loans having tenor up to one year, and not less than {cool_long} for loans of longer tenor, by paying the principal and the proportionate APR without any penalty.",
            ]),
            ("Key Fact Statement and Disclosures", [
                "A KFS in the format at Annex II shall be provided to the borrower before the execution of the contract. Any fees or charges not mentioned in the KFS cannot be charged to the borrower at any stage during the term of the loan without explicit consent.",
                "The DLA shall display the names of all REs with whom the LSP has partnered, and the sanction letter shall be issued on the letterhead of the RE. A list of DLAs operated by the RE and by each LSP shall be published on the RE's website.",
            ]),
            ("Due Diligence and Conduct of LSPs", [
                "REs shall conduct enhanced due diligence before entering into a partnership with an LSP, taking into account its technical abilities, data privacy policies and storage systems, fairness in conduct with borrowers and ability to comply with regulations.",
                "REs shall periodically review the conduct of the LSPs engaged by them. Recovery agents engaged by LSPs shall be bound by the instructions on conduct of recovery agents, and the RE shall communicate the details of the recovery agent to the borrower at the time of assigning the account.",
                "A borrower complaint against an LSP or a DLA that is not resolved within {lsp_grievance} may be lodged by the borrower with the Ombudsman. The grievance redressal officer's contact details shall be prominently displayed on the DLA and the website of the LSP.",
            ]),
            ("Technology and Data Requirements", [
                "REs shall ensure that DLAs desist from accessing mobile phone resources such as files and media, contact list, call logs and telephony functions. A one-time access may be taken for camera, microphone and location as necessary for on-boarding and KYC, with the explicit consent of the borrower.",
                "All data shall be stored only in servers located in India. Where borrower data is processed outside India, it shall be deleted from the foreign servers within {data_abroad} of processing and brought back to India.",
                "REs shall put in place a system to flag transactions in borrower accounts linked to digital loans where a single UPI or IMPS credit exceeds {single_credit}, or cumulative credits in a period of 30 days exceed {cum_credit}. Flagged transactions shall be reviewed by an officer not below the rank of Scale III.",
            ]),
            ("Default Loss Guarantee Arrangements", [
                "An RE may enter into a DLG arrangement only with an LSP or another RE with which it has an outsourcing arrangement. The total amount of DLG cover on any outstanding portfolio specified upfront shall not exceed {fldg} of the amount of that loan portfolio.",
                "The DLG shall be invoked within a maximum overdue period of 120 days, unless the borrower makes good the dues. REs shall disclose on their website the number of portfolios and the amount covered under DLG on a quarterly basis.",
            ]),
        ],
        faq=[
            ("What is the minimum cooling-off period for a digital loan?", "The cooling-off period must be not less than {cool_short} for loans of tenor up to one year and not less than {cool_long} for loans of tenor above one year."),
            ("Can an LSP collect repayments in its own account?", "No. Repayments must be made by the borrower directly into the RE's bank account. Pool or pass-through accounts of third parties are not permitted."),
            ("What is the cap on Default Loss Guarantee?", "The DLG cover must not exceed {fldg} of the amount of the loan portfolio covered."),
            ("Within how many days must an LSP resolve a borrower complaint?", "If a complaint is not resolved within {lsp_grievance}, the borrower may approach the Ombudsman."),
            ("Can a DLA access the borrower's contact list?", "No. DLAs must not access contact lists, call logs, files or media. Only one-time access to camera, microphone and location for KYC is allowed, with explicit consent."),
            ("Is the APR to include processing fees?", "Yes. The APR is all-inclusive and covers processing fee, verification and maintenance charges, but excludes contingent charges such as penal charges and late payment fees."),
        ],
        form=("Form DL-Q: Quarterly return on digital loans", [
            ("Name of the RE and RE code", "Text"), ("Quarter ending", "DD-MM-YYYY"), ("Number of DLAs (own)", "Number"), ("Number of LSPs engaged", "Number"),
            ("Digital loans sanctioned (number)", "Number"), ("Digital loans sanctioned (amount, Rs crore)", "Amount"),
            ("Loans exited in cooling-off period", "Number"), ("Portfolios under DLG", "Number"), ("DLG cover (Rs crore)", "Amount"),
            ("Transactions flagged under monitoring thresholds", "Number"), ("Complaints against LSPs received / resolved", "Number"),
        ]),
    ),
    # ------------------------------------------------------------------ UPI
    dict(
        code="UPI", name="Unified Payments Interface (UPI) Transactions",
        md_title="Payment Systems (Unified Payments Interface) Directions",
        dept="DPSS", dept_name="Department of Payment and Settlement Systems", div="PD", file="02.27.019",
        addressees=BANKS + PSOS, applies=["SCB", "SFB", "PB", "UCB"],
        tier="general", related=["DATA", "GRV", "PPI"], pr_kind="data",
        facts=dict(
            upi_limit=F("general per-transaction limit for person-to-person UPI payments", "rs", [100000, 100000, 100000, 100000, 100000], "max"),
            upi_special=F("per-transaction limit for UPI payments to hospitals, educational institutions and tax payments", "rs", [100000, 500000, 500000, 500000, 500000], "max"),
            lite_txn=F("per-transaction limit for UPI Lite", "rs", [200, 500, 1000, 1000, 2000], "max"),
            lite_bal=F("maximum balance in a UPI Lite on-device wallet", "rs", [2000, 2000, 5000, 5000, 5000], "max"),
            new_user=F("limit on the first transaction of a newly registered UPI user within 24 hours", "rs", [5000, 5000, 5000, 5000, 5000], "max"),
            tat_upi=F("turn-around time for auto-reversal of failed UPI transactions", "text", ["T+1 day", "T+1 day", "T+1 day", "T+1 day", "T+0 (same day)"]),
            comp_day=F("compensation payable per day of delay beyond the turn-around time", "rs", [100, 100, 100, 100, 150], "min"),
        ),
        defs=[
            ("UPI", "the Unified Payments Interface, a payment system that enables instant fund transfers between bank accounts through a mobile device using a Virtual Payment Address."),
            ("Virtual Payment Address (VPA)", "a unique identifier mapped to a bank account of a customer, used to send and receive payments without sharing account details."),
            ("UPI Lite", "an on-device wallet that enables low-value UPI transactions without real-time debit to the underlying bank account and without UPI PIN."),
            ("Payment Service Provider (PSP)", "a bank that provides UPI services to customers through its own app or through a Third-Party Application Provider."),
            ("Third-Party Application Provider (TPAP)", "a non-bank entity that provides a UPI application to customers through a PSP bank."),
            ("Turn-Around Time (TAT)", "the time within which a failed or disputed transaction is to be resolved, counted from the date of the transaction (T)."),
        ],
        sections=[
            ("Transaction Limits", [
                "The general per-transaction limit for person-to-person UPI payments shall be {upi_limit}. Payment System Participants may set a lower limit based on their risk assessment and shall display such limits on their apps.",
                "The per-transaction limit for payments to hospitals and educational institutions, payments towards taxes, and payments under the Retail Direct Scheme shall be {upi_special}, subject to verification of the merchant category code.",
                "A newly registered UPI user, or a user who has changed device or mobile number, shall not be permitted to transact above {new_user} in the first 24 hours, as a measure against account takeover fraud.",
            ]),
            ("UPI Lite", [
                "UPI Lite shall permit transactions of up to {lite_txn} each without the requirement of an additional factor of authentication. The total balance in a UPI Lite wallet shall not exceed {lite_bal} at any point of time.",
                "Auto top-up of the UPI Lite wallet from the linked bank account may be enabled with a mandate given by the customer. The balance in the wallet shall be transferred back to the bank account on de-registration of the wallet or on change of device.",
                "Since UPI Lite transactions are not authenticated with a PIN, PSPs shall provide the customer an option to disable UPI Lite and to set a lower wallet limit in the app.",
            ]),
            ("Failed Transactions and Customer Compensation", [
                "Where an account is debited but the beneficiary is not credited, auto-reversal shall be effected within the TAT of {tat_upi}. Failure to do so shall attract compensation of {comp_day} for every day of delay beyond the TAT, credited to the customer without any claim being made.",
                "PSPs shall provide an online dispute redressal mechanism within the app for UPI transactions, including the facility to track the status of a complaint. The reference number of the transaction shall be shown to the customer for every complaint.",
            ]),
            ("Risk Management and Fraud Prevention", [
                "Banks shall implement device binding, SIM binding and velocity checks for UPI transactions. Requests to collect money from a VPA not saved in the payer's contacts shall carry a visible warning.",
                "Collect requests above a value of Rs 2,000 shall be permitted only from verified merchants. Banks shall monitor accounts receiving a large number of UPI credits from unrelated senders, which may be indicative of mule accounts.",
                "Participants shall share data on fraudulent VPAs and mule accounts with the Digital Intelligence Platform within one working day of detection.",
            ]),
        ],
        faq=[
            ("What is the maximum amount per UPI transaction?", "The general limit is {upi_limit} per transaction. For payments to hospitals, educational institutions and tax payments the limit is {upi_special}."),
            ("What is the limit for UPI Lite?", "Each UPI Lite transaction can be up to {lite_txn}, and the wallet balance cannot exceed {lite_bal} at any time."),
            ("What happens if money is debited but not credited to the beneficiary?", "The amount must be auto-reversed within {tat_upi}. If not, the customer gets {comp_day} per day of delay, without having to claim it."),
            ("Why is there a lower limit for new users?", "A newly registered user, or a user on a new device, can transact only up to {new_user} in the first 24 hours to reduce account takeover fraud."),
            ("Can a customer switch off UPI Lite?", "Yes. PSPs must give customers an option in the app to disable UPI Lite and to set a lower wallet limit."),
        ],
        form=("Form UPI-M: Monthly statement on UPI operations", [
            ("Name of the PSP bank", "Text"), ("Month", "MM-YYYY"), ("Total UPI transactions (number)", "Number"), ("Total UPI transactions (value, Rs crore)", "Amount"),
            ("UPI Lite transactions (number)", "Number"), ("Failed transactions", "Number"), ("Failed transactions reversed within TAT", "Number"),
            ("Compensation paid (Rs)", "Amount"), ("Fraud cases reported", "Number"), ("Mule accounts identified", "Number"),
        ]),
    ),
    # ------------------------------------------------------------------ PPI
    dict(
        code="PPI", name="Prepaid Payment Instruments (PPIs)",
        md_title="Prepaid Payment Instruments Directions",
        dept="DPSS", dept_name="Department of Payment and Settlement Systems", div="AD", file="02.14.006",
        addressees=BANKS + ["All authorised non-bank Prepaid Payment Instrument issuers"], applies=["SCB", "SFB", "PB"],
        tier="general", related=["KYC", "UPI", "DATA"], pr_kind="penalty",
        facts=dict(
            small_load=F("monthly loading limit for small PPIs", "rs", [10000, 10000, 10000, 10000, 10000], "max"),
            small_year=F("annual loading limit for small PPIs", "rs", [120000, 120000, 120000, 120000, 120000], "max"),
            full_out=F("maximum amount outstanding in a full-KYC PPI", "rs", [200000, 200000, 200000, 500000, 500000], "max"),
            cash_wd=F("cash withdrawal limit per transaction from a full-KYC PPI", "rs", [2000, 2000, 2000, 2000, 2000], "max"),
            cash_wd_month=F("monthly cash withdrawal limit from a full-KYC PPI", "rs", [10000, 10000, 10000, 10000, 10000], "max"),
            convert=F("period within which a small PPI must be converted to a full-KYC PPI", "months", [24, 24, 18, 18, 12], "max"),
            escrow=F("minimum net worth of a non-bank PPI issuer", "crore", [5, 5, 15, 15, 15], "min"),
        ),
        defs=[
            ("Prepaid Payment Instrument (PPI)", "an instrument that facilitates purchase of goods and services, financial services, remittance facilities, etc., against the value stored therein."),
            ("Small PPI", "a PPI issued after obtaining minimum details of the holder, including a mobile number verified with OTP and a self-declaration of name and a unique identity number."),
            ("Full-KYC PPI", "a PPI issued after completing the Know Your Customer process of the holder."),
            ("Gift PPI", "a PPI meant only for purchase of goods and services, which cannot be reloaded and cannot be used for cash withdrawal or fund transfer."),
            ("Escrow Account", "the account maintained by a non-bank PPI issuer with a scheduled commercial bank, in which the amount collected against PPIs issued is kept."),
        ],
        sections=[
            ("Small PPIs", [
                "Small PPIs may be issued on obtaining the mobile number verified with OTP and a self-declaration of name and unique identity or identification number of any mandatory document. The amount loaded in such PPIs during any month shall not exceed {small_load} and the total amount loaded during the financial year shall not exceed {small_year}.",
                "Small PPIs shall be used only for purchase of goods and services. Cash withdrawal and funds transfer shall not be permitted. The issuer shall give an option to close the PPI at any time and transfer the balance to the source account.",
                "A small PPI shall be converted into a full-KYC PPI within {convert} of issue. If not converted, no further credit shall be allowed in the PPI, but the holder may use the balance available.",
            ]),
            ("Full-KYC PPIs", [
                "Full-KYC PPIs may be issued after completing KYC of the holder. The amount outstanding shall not exceed {full_out} at any point of time. Funds transfer to own bank account and to pre-registered beneficiaries shall be permitted.",
                "Cash withdrawal from full-KYC PPIs issued by banks and non-banks shall be permitted up to {cash_wd} per transaction, within an overall monthly limit of {cash_wd_month} across all channels, with mandatory additional factor of authentication.",
            ]),
            ("Eligibility and Capital of Non-bank Issuers", [
                "Non-bank entities seeking authorisation shall have a minimum positive net worth of {escrow}, as per the latest audited balance sheet, at the time of application and shall maintain it on an ongoing basis.",
                "Non-bank PPI issuers shall maintain the outstanding balance in an escrow account with a scheduled commercial bank. The issuer shall be permitted to maintain an additional escrow account with a different bank, with prior intimation to the Reserve Bank.",
                "The escrow balance shall not be less than the outstanding value of PPIs and payments due to merchants at the end of the day, and a certificate to this effect, signed by the auditor, shall be submitted every quarter.",
            ]),
            ("Interoperability and Customer Protection", [
                "Full-KYC PPIs shall be interoperable through cards and UPI. Issuers shall disclose all charges on their website and in the app, and shall not levy any charge for transactions within the PPI system unless disclosed upfront.",
                "PPI issuers shall provide an option to block the PPI through multiple channels including a 24x7 helpline. The liability of the customer in unauthorised transactions shall be limited as per the framework applicable to the issuer.",
            ]),
        ],
        faq=[
            ("How much can be loaded in a small PPI?", "Up to {small_load} in a month and up to {small_year} in a financial year."),
            ("What is the maximum balance in a full-KYC PPI?", "The amount outstanding in a full-KYC PPI cannot exceed {full_out} at any time."),
            ("Can cash be withdrawn from a PPI?", "Only from full-KYC PPIs, up to {cash_wd} per transaction and {cash_wd_month} per month across all channels, with additional factor of authentication."),
            ("What happens if a small PPI is not converted to full KYC?", "It must be converted within {convert}. If not, no further credits are allowed, though the holder can use the existing balance."),
            ("What is the net worth requirement for a non-bank PPI issuer?", "A minimum positive net worth of {escrow} at the time of application, maintained on an ongoing basis."),
        ],
        form=("Form PPI-Q: Quarterly return of PPI issuers", [
            ("Name of the issuer", "Text"), ("Quarter ending", "DD-MM-YYYY"), ("Small PPIs outstanding", "Number"), ("Full-KYC PPIs outstanding", "Number"),
            ("Value loaded during the quarter (Rs crore)", "Amount"), ("Escrow balance at quarter end (Rs crore)", "Amount"),
            ("Small PPIs converted to full KYC", "Number"), ("Cash withdrawal transactions", "Number"), ("Complaints received / resolved", "Number"),
        ]),
    ),
    # ------------------------------------------------------------------ NBFC
    dict(
        code="NBFC", name="Scale Based Regulation of Non-Banking Financial Companies",
        md_title="Non-Banking Financial Company - Scale Based Regulation Directions",
        dept="DoR", dept_name="Department of Regulation", div="NBFC", file="03.10.001",
        addressees=NBFCS, applies=["NBFC"],
        tier="general", related=["CLM", "DL", "FPC"], pr_kind="launch",
        facts=dict(
            base_layer=F("asset size threshold for NBFCs in the Middle Layer", "crore", [1000, 1000, 1000, 1000, 1500], "min"),
            npa_days=F("overdue period for classification of an asset as NPA by NBFCs in the Base Layer", "days", [150, 120, 90, 90, 90], "max"),
            cet1=F("minimum Common Equity Tier 1 capital for NBFCs in the Upper Layer", "pct", [9, 9, 9, 9, 10], "min"),
            ipo_fin=F("ceiling on IPO financing per borrower", "rs", [10000000, 10000000, 10000000, 10000000, 2500000], "max"),
            single_exp=F("single borrower exposure limit as a share of Tier 1 capital for NBFCs in the Middle Layer", "pct", [20, 20, 25, 25, 25], "max"),
            ccr_cool=F("minimum residency of an NBFC in the Upper Layer before it can move out", "years", [5, 5, 5, 5, 5], "min"),
        ),
        defs=[
            ("Base Layer (NBFC-BL)", "non-deposit taking NBFCs below the asset size threshold of the Middle Layer, and NBFCs undertaking specified activities such as peer to peer lending and Account Aggregation."),
            ("Middle Layer (NBFC-ML)", "all deposit taking NBFCs irrespective of asset size, and non-deposit taking NBFCs with asset size at or above the prescribed threshold."),
            ("Upper Layer (NBFC-UL)", "NBFCs specifically identified by the Reserve Bank as warranting enhanced regulatory requirement based on a set of parameters and scoring methodology."),
            ("Common Equity Tier 1 (CET1)", "the highest quality capital, comprising paid-up equity shares, share premium, statutory reserves and retained earnings, net of regulatory adjustments."),
            ("Core Banking Solution (CBS)", "a networked environment that allows centralised processing of transactions across branches of an NBFC."),
        ],
        sections=[
            ("Layered Structure", [
                "The regulatory structure for NBFCs shall comprise four layers based on their size, activity and perceived riskiness: Base Layer, Middle Layer, Upper Layer and a possible Top Layer. Non-deposit taking NBFCs with asset size of {base_layer} and above shall be in the Middle Layer.",
                "An NBFC once categorised as NBFC-UL shall be subject to enhanced regulatory requirement for at least {ccr_cool} from its last appearance in the category, even if it does not meet the parametric criteria in the subsequent years.",
            ]),
            ("Capital and Prudential Norms", [
                "NBFCs in the Upper Layer shall maintain a Common Equity Tier 1 capital of at least {cet1} of risk weighted assets. NBFCs in the Middle Layer shall maintain a minimum Tier 1 capital of 10 per cent.",
                "The overdue period for classification of an asset as non-performing by NBFCs in the Base Layer shall be more than {npa_days}. NBFCs in the Middle and Upper Layers shall follow a 90 days overdue norm.",
                "NBFCs in the Middle Layer shall not have exposure to a single borrower exceeding {single_exp} of their Tier 1 capital. A further 5 per cent may be permitted with the approval of the Board for infrastructure lending.",
            ]),
            ("Governance", [
                "NBFCs in the Middle and Upper Layers shall constitute a Risk Management Committee, a Nomination and Remuneration Committee and an IT Strategy Committee. At least one director shall have relevant experience of having worked in a bank or NBFC.",
                "NBFCs in the Upper Layer shall appoint a functionally independent Chief Compliance Officer for a minimum tenure of three years, who shall not be removed before completion of the tenure except with explicit prior approval of the Board.",
                "Financing of subscription to an Initial Public Offer shall not exceed {ipo_fin} per borrower. NBFCs may fix more conservative limits.",
            ]),
            ("Core Banking and Technology", [
                "NBFCs in the Middle Layer with 10 or more fixed point service delivery units shall implement a Core Banking Solution. Middle Layer NBFCs with fewer branches may implement it on a voluntary basis.",
                "NBFCs shall carry out an IS audit at least once a year, covering application controls, information security and business continuity, and shall place the findings before the Audit Committee.",
            ]),
        ],
        faq=[
            ("What is the asset size threshold for the Middle Layer?", "Non-deposit taking NBFCs with asset size of {base_layer} and above fall in the Middle Layer. All deposit taking NBFCs are in the Middle Layer regardless of size."),
            ("What is the NPA classification norm for Base Layer NBFCs?", "Base Layer NBFCs classify an asset as NPA when overdue for more than {npa_days}. Middle and Upper Layer NBFCs follow 90 days."),
            ("What CET1 must an Upper Layer NBFC maintain?", "At least {cet1} of risk weighted assets."),
            ("Is there a cap on IPO financing?", "Yes, IPO financing cannot exceed {ipo_fin} per borrower."),
            ("Can an NBFC move out of the Upper Layer in the next year?", "No. It remains subject to enhanced requirements for at least {ccr_cool} from its last appearance in the category."),
        ],
        form=("Form NBS-ML: Quarterly prudential return of NBFC-ML", [
            ("Name of the NBFC and CoR number", "Text"), ("Quarter ending", "DD-MM-YYYY"), ("Total assets (Rs crore)", "Amount"), ("Tier 1 capital (Rs crore)", "Amount"),
            ("CRAR (per cent)", "Percent"), ("Gross NPA (Rs crore)", "Amount"), ("Net NPA (Rs crore)", "Amount"), ("Largest single borrower exposure (per cent of Tier 1)", "Percent"),
            ("IPO financing outstanding (Rs crore)", "Amount"), ("Number of branches", "Number"),
        ]),
    ),
    # ------------------------------------------------------------------ FRM
    dict(
        code="FRM", name="Fraud Risk Management",
        md_title="Fraud Risk Management Directions",
        dept="DoS", dept_name="Department of Supervision", div="FMG", file="23.04.001",
        addressees=BANKS + NBFCS + AIFIS, applies=["SCB", "SFB", "PB", "UCB", "NBFC"],
        tier="restricted", related=["KYC", "CSITE", "CIC"], pr_kind="penalty",
        facts=dict(
            fmr_days=F("time for reporting a fraud to the Reserve Bank (FMR) after classification", "days", [21, 14, 14, 7, 7], "max"),
            rfa_days=F("time to decide on classifying a Red Flagged Account as fraud", "days", [180, 180, 180, 180, 120], "max"),
            scbmf=F("fraud amount above which cases are monitored by the Special Committee of the Board", "rs", [10000000, 10000000, 5000000, 5000000, 5000000], "min"),
            police=F("fraud amount above which a complaint is lodged with the CBI (public sector banks)", "rs", [30000000, 30000000, 30000000, 30000000, 30000000], "min"),
            scn_days=F("minimum time given to a person to respond to a show cause notice before classification as fraud", "days", [14, 21, 21, 21, 21], "min"),
            staff_acc=F("time for completing staff accountability examination", "months", [6, 6, 6, 6, 3], "max"),
        ),
        defs=[
            ("Fraud", "a deliberate act of omission or commission by any person, carried out in the course of a banking transaction or in the books of accounts maintained by the RE, resulting in wrongful gain to any person and wrongful loss to the RE or its customers."),
            ("Early Warning Signal (EWS)", "an indicator that may point to the possibility of fraudulent activity in an account, used to trigger closer monitoring."),
            ("Red Flagged Account (RFA)", "an account where suspicion of fraudulent activity is thrown up by the presence of one or more EWS indicators."),
            ("Fraud Monitoring Return (FMR)", "the return in which frauds are reported to the Reserve Bank through the Central Information Management System."),
            ("Special Committee of the Board for Monitoring and Follow-up of cases of Frauds (SCBMF)", "a committee of the Board constituted to monitor and review high value frauds."),
        ],
        sections=[
            ("Governance and Organisational Structure", [
                "Every RE shall have a Board-approved policy on fraud risk management delineating the roles and responsibilities of the Board, its committees and senior management. The policy shall be reviewed at least once in three years.",
                "Frauds involving an amount of {scbmf} and above shall be monitored and reviewed by the SCBMF, which shall meet at least once a quarter and whenever a fraud of that size is reported.",
                "The REs shall set up a Fraud Risk Management Committee of senior executives, headed by an official not below the rank of General Manager, to oversee the effectiveness of the fraud risk management framework.",
            ]),
            ("Early Warning Signals and Red Flagging", [
                "REs shall put in place a framework of Early Warning Signals integrated with the Core Banking Solution, so that alerts are generated automatically. An account shall be red flagged where one or more EWS indicators point to possible fraud.",
                "The RE shall decide on whether a Red Flagged Account is to be classified as fraud, or the red flag is to be removed, within {rfa_days} from the date of red flagging. A forensic audit may be commissioned where needed.",
            ]),
            ("Classification and Principles of Natural Justice", [
                "Before classifying an account as fraud, the RE shall issue a detailed show cause notice to the persons, entities and promoters, giving them not less than {scn_days} to respond. A reasoned order shall be passed after considering the reply.",
                "Staff accountability examination shall be completed within {staff_acc} from the date of classification of a fraud. The outcome shall be placed before the Audit Committee of the Board.",
            ]),
            ("Reporting of Frauds", [
                "Frauds shall be reported to the Reserve Bank through FMR within {fmr_days} from the date of classification as fraud. Delays in reporting shall be examined and responsibility fixed.",
                "Public sector banks shall lodge complaints with the Central Bureau of Investigation in cases of frauds involving {police} and above. Cases below this amount shall be reported to the State Police.",
                "REs shall report cases of attempted frauds involving Rs 25 lakh or more to the Audit Committee of the Board, with details of the modus operandi and the measures taken to prevent recurrence.",
            ]),
        ],
        faq=[
            ("Within how many days must a fraud be reported to the Reserve Bank?", "Within {fmr_days} from the date of classification as fraud, through the FMR."),
            ("How long can an account remain red flagged?", "The RE must decide within {rfa_days} from the date of red flagging whether to classify it as fraud or remove the red flag."),
            ("Must the borrower be heard before classification as fraud?", "Yes. A show cause notice giving at least {scn_days} to respond must be issued, and a reasoned order passed."),
            ("Which frauds are monitored by the SCBMF?", "Frauds of {scbmf} and above."),
            ("When must staff accountability be completed?", "Within {staff_acc} from the date of classification."),
        ],
        form=("Form FMR-1: Report on fraud", [
            ("Name of the RE and RE code", "Text"), ("Fraud number (RE internal)", "Text"), ("Date of occurrence", "DD-MM-YYYY"), ("Date of detection", "DD-MM-YYYY"),
            ("Date of classification", "DD-MM-YYYY"), ("Amount involved (Rs)", "Amount"), ("Area of operation (deposit, advance, cyber, card)", "Code"),
            ("Modus operandi", "Text"), ("Whether reported to police / CBI", "Yes/No"), ("Amount recovered (Rs)", "Amount"), ("Staff accountability status", "Code"),
        ]),
    ),
    # ------------------------------------------------------------------ CSITE
    dict(
        code="CSITE", name="Information Technology Governance and Cyber Security",
        md_title="Information Technology Governance, Risk, Controls and Assurance Practices Directions",
        dept="DoS", dept_name="Department of Supervision", div="CSITEG", file="31.01.015",
        addressees=BANKS + NBFCS + AIFIS, applies=["SCB", "SFB", "PB", "UCB", "NBFC"],
        tier="restricted", related=["OUT", "FRM", "DATA"], pr_kind="launch",
        facts=dict(
            incident=F("time within which a cyber security incident must be reported to the Reserve Bank", "hours", [6, 6, 4, 2, 2], "max"),
            rto=F("Recovery Time Objective for critical information systems", "hours", [4, 4, 2, 2, 2], "max"),
            rpo=F("Recovery Point Objective for critical information systems", "minutes", [30, 30, 15, 15, 15], "max"),
            itsc=F("minimum frequency of IT Strategy Committee meetings", "text", ["once a quarter", "once a quarter", "once a quarter", "once a quarter", "once every two months"]),
            vapt=F("frequency of vulnerability assessment and penetration testing for critical systems", "text", ["once a year", "once in six months", "once in six months", "once in six months", "once a quarter"]),
            logs=F("retention period for security logs", "days", [180, 180, 365, 365, 365], "min"),
            dr_drill=F("frequency of disaster recovery drills for critical systems", "text", ["once a year", "once in six months", "once in six months", "once in six months", "once in six months"]),
        ),
        defs=[
            ("Cyber Security Incident", "an event that compromises the confidentiality, integrity or availability of an information system or the information it processes, stores or transmits."),
            ("Recovery Time Objective (RTO)", "the maximum time within which a critical system must be restored after a disruption."),
            ("Recovery Point Objective (RPO)", "the maximum tolerable period for which data might be lost due to a disruption."),
            ("Security Operations Centre (SOC)", "a centralised function that monitors, detects, analyses and responds to cyber security events on a 24x7 basis."),
            ("Critical Information System", "a system whose failure would significantly affect the RE's ability to serve customers, meet regulatory obligations or protect customer data."),
        ],
        sections=[
            ("IT Governance", [
                "The Board shall constitute an IT Strategy Committee comprising at least three directors, of whom the Chairperson shall be an independent director with substantial IT expertise. The committee shall meet at least {itsc}.",
                "The RE shall appoint a Chief Information Security Officer (CISO) of sufficiently senior level, who shall report directly to the Executive Director or the Chief Risk Officer and shall not have any business targets.",
            ]),
            ("Cyber Security Operations", [
                "REs shall establish a Security Operations Centre for continuous monitoring. Security logs shall be retained for at least {logs} and shall be protected against tampering.",
                "Every cyber security incident, whether successful or attempted, shall be reported to the Reserve Bank within {incident} of detection, followed by a detailed root cause analysis within 14 days.",
                "Vulnerability assessment and penetration testing of critical systems and internet facing applications shall be carried out at least {vapt}, and the findings closed within the timelines approved by the IT Strategy Committee.",
            ]),
            ("Business Continuity and Disaster Recovery", [
                "REs shall define a Recovery Time Objective of not more than {rto} and a Recovery Point Objective of not more than {rpo} for critical information systems.",
                "Disaster recovery drills of critical systems shall be conducted at least {dr_drill}, and the RE shall run the operations from the disaster recovery site for a meaningful duration during the drill.",
            ]),
            ("Change and Patch Management", [
                "REs shall have a documented change management process under which every change to production systems is tested, approved and recorded. Emergency changes shall be ratified within three working days.",
                "Critical security patches shall be applied within the timelines prescribed by the RE's patch management policy, which shall in no case exceed 30 days for internet facing systems.",
            ]),
        ],
        faq=[
            ("Within what time must a cyber incident be reported?", "Within {incident} of detection, followed by a root cause analysis within 14 days."),
            ("What RTO and RPO apply to critical systems?", "An RTO of not more than {rto} and an RPO of not more than {rpo}."),
            ("How often must VAPT be done?", "At least {vapt} for critical systems and internet facing applications."),
            ("How long must security logs be kept?", "At least {logs}."),
            ("Can the CISO have business targets?", "No. The CISO must not have any business targets and must report to the Executive Director or Chief Risk Officer."),
        ],
        form=("Form CSI-1: Cyber security incident report", [
            ("Name of the RE", "Text"), ("Incident reference", "Text"), ("Date and time of detection", "DD-MM-YYYY HH:MM"), ("Date and time of reporting", "DD-MM-YYYY HH:MM"),
            ("Type of incident (phishing, ransomware, DDoS, data leak, other)", "Code"), ("Systems affected", "Text"), ("Customers affected", "Number"),
            ("Financial loss (Rs)", "Amount"), ("Whether data exfiltrated", "Yes/No"), ("Containment status", "Code"),
        ]),
    ),
    # ------------------------------------------------------------------ OUT
    dict(
        code="OUT", name="Outsourcing of Information Technology Services",
        md_title="Outsourcing of Information Technology Services Directions",
        dept="DoR", dept_name="Department of Regulation", div="ORG", file="21.04.158",
        addressees=BANKS + NBFCS, applies=["SCB", "SFB", "PB", "UCB", "NBFC"],
        tier="restricted", related=["CSITE", "DATA", "DL"], pr_kind=None,
        facts=dict(
            out_review=F("frequency of review of material outsourcing arrangements", "text", ["once a year", "once a year", "once a year", "once a year", "once in six months"]),
            out_notify=F("time to inform the Reserve Bank of a material outsourcing arrangement", "days", [None, None, 30, 30, 15], "max"),
            exit_time=F("minimum notice period in the exit clause of an outsourcing agreement", "days", [60, 60, 90, 90, 90], "min"),
            sp_breach=F("time within which a service provider must report a security breach to the RE", "hours", [24, 12, 6, 6, 2], "max"),
            audit_cycle=F("frequency of audit of a service provider handling critical services", "text", ["once in two years", "once a year", "once a year", "once a year", "once a year"]),
        ),
        defs=[
            ("Outsourcing", "the use of a third party to perform activities on a continuing basis that would normally be undertaken by the RE itself."),
            ("Material Outsourcing of IT Services", "arrangements which, if disrupted, have the potential to significantly impact the RE's business operations, reputation, profitability or customer service."),
            ("Service Provider", "a third party, including a group entity, that provides IT services or IT-enabled services to the RE."),
            ("Concentration Risk", "the risk arising from dependence on a single service provider for multiple material services."),
        ],
        sections=[
            ("Governance of Outsourcing", [
                "The Board shall approve a policy on outsourcing of IT services covering the criteria for selection of activities and service providers, delegation of authority, and mechanisms for monitoring and review. Material outsourcing arrangements shall be reviewed at least {out_review}.",
                "The RE shall inform the Reserve Bank of every material outsourcing arrangement within {out_notify} of entering into it, through the format prescribed in the Annex.",
            ]),
            ("Due Diligence and Agreement", [
                "Due diligence shall cover the service provider's financial soundness, past track record, information security practices and ability to meet regulatory requirements. Concentration risk shall be assessed where a service provider serves multiple REs.",
                "The outsourcing agreement shall provide for the right of the RE and the Reserve Bank to access and audit the service provider, and an exit clause with a notice period of not less than {exit_time}.",
                "The service provider shall be bound to report any security breach affecting the RE's data within {sp_breach} of its detection.",
            ]),
            ("Monitoring and Audit", [
                "Service providers handling critical services shall be audited at least {audit_cycle}, either by the RE's internal audit or by an independent auditor engaged by the RE.",
                "Sub-contracting of material services shall require the prior approval of the RE, and the sub-contractor shall be subject to the same controls as the primary service provider.",
            ]),
            ("Cloud Computing", [
                "REs adopting cloud services shall ensure that the cloud service provider's data centres hosting the RE's data are located in India, and that the RE has the ability to retrieve its data in a usable format at exit.",
                "REs shall implement encryption of data at rest and in transit, with the encryption keys under the RE's control, and shall monitor the cloud environment through the SOC.",
            ]),
        ],
        faq=[
            ("Must the Reserve Bank be informed of outsourcing arrangements?", "Material outsourcing arrangements must be reported within {out_notify} of entering into them."),
            ("What is the minimum exit notice?", "The agreement must have an exit clause with a notice period of not less than {exit_time}."),
            ("When must a service provider report a breach?", "Within {sp_breach} of detection."),
            ("Can cloud data be hosted outside India?", "No. Data centres hosting the RE's data must be located in India."),
        ],
        form=("Form OUT-1: Intimation of material outsourcing", [
            ("Name of the RE", "Text"), ("Name of the service provider", "Text"), ("Services outsourced", "Text"), ("Date of agreement", "DD-MM-YYYY"),
            ("Contract value (Rs crore)", "Amount"), ("Location of data", "Text"), ("Whether sub-contracting permitted", "Yes/No"), ("Exit notice period (days)", "Number"),
        ]),
    ),
    # ------------------------------------------------------------------ INT
    dict(
        code="INT", name="Interest Rate on Advances and Penal Charges",
        md_title="Interest Rate on Advances Directions",
        dept="DoR", dept_name="Department of Regulation", div="MRG", file="13.03.00",
        addressees=[b for b in BANKS if "Payments" not in b] + NBFCS, applies=["SCB", "SFB", "UCB", "NBFC"],
        tier="general", related=["FPC", "GRV", "CC"], pr_kind=None,
        facts=dict(
            eblr_reset=F("maximum interval between resets of interest rate under the external benchmark", "months", [3, 3, 3, 3, 3], "max"),
            spread_lock=F("minimum period for which the credit spread is kept unchanged except for change in credit risk", "years", [3, 3, 3, 3, 3], "min"),
            mclr_review=F("frequency of review of MCLR", "text", ["every month", "every month", "every month", "every month", "every month"]),
            foreclose=F("foreclosure charge on floating rate term loans to individuals for non-business purposes", "text", ["nil", "nil", "nil", "nil", "nil"]),
            switch_fixed=F("number of times a borrower may switch from floating to fixed rate during the tenor", "text", ["not specified", "at least once", "at least twice", "at least twice", "at least three times"]),
            penal_notice=F("advance notice of change in penal charge policy to existing borrowers", "days", [None, 30, 30, 30, 30], "min"),
        ),
        defs=[
            ("External Benchmark", "a benchmark rate published by an independent source, such as the policy repo rate or a Treasury Bill yield, to which floating rate loans are linked."),
            ("Marginal Cost of Funds based Lending Rate (MCLR)", "the internal benchmark lending rate computed from the marginal cost of funds, negative carry on CRR, operating costs and tenor premium."),
            ("Spread", "the component of the lending rate over the benchmark, comprising credit risk premium and business strategy premium."),
            ("Penal Charges", "charges levied for non-compliance with material terms and conditions of the loan contract, which shall not be in the nature of penal interest added to the rate of interest."),
        ],
        sections=[
            ("External Benchmark Linked Lending", [
                "All new floating rate personal or retail loans and floating rate loans to micro and small enterprises shall be linked to an external benchmark. The interest rate under the external benchmark shall be reset at least once in {eblr_reset}.",
                "The credit risk premium may undergo change only when the borrower's credit assessment undergoes a substantial change, as agreed upon in the loan contract. Other components of spread may be altered once in {spread_lock}.",
                "The MCLR shall be reviewed and published {mclr_review}. Banks shall publish the MCLR of different tenors on their website.",
            ]),
            ("Reset of Floating Interest Rate on Equated Monthly Instalment based Loans", [
                "At the time of sanction, the RE shall clearly communicate to the borrower the possible impact of change in benchmark interest rate on the loan, leading to changes in EMI or tenor or both.",
                "At the time of reset of interest rates, the RE shall provide the option to the borrower to switch over to a fixed rate, and the borrower shall be allowed to switch {switch_fixed} during the tenor of the loan. All applicable charges for switching shall be disclosed upfront.",
                "No foreclosure charges or pre-payment penalties shall be levied on floating rate term loans sanctioned to individual borrowers for purposes other than business; the charge shall be {foreclose}.",
            ]),
            ("Penal Charges in Loan Accounts", [
                "Penalty for non-compliance with material terms and conditions of the loan contract shall be treated as penal charges and shall not be levied in the form of penal interest added to the rate of interest charged on the advances. There shall be no capitalisation of penal charges.",
                "The quantum and reason for penal charges shall be clearly disclosed in the loan agreement and in the KFS. Changes in the penal charges policy shall be communicated to existing borrowers at least {penal_notice} in advance.",
            ]),
        ],
        faq=[
            ("How often is the EBLR reset?", "At least once in {eblr_reset}."),
            ("Can a borrower switch from floating to fixed rate?", "Yes. At the time of reset the borrower must be offered the option, and may switch {switch_fixed} during the tenor."),
            ("Are foreclosure charges allowed on floating rate home loans?", "For individuals borrowing for non-business purposes the foreclosure charge is {foreclose}."),
            ("Can penal charges be added to the interest rate?", "No. Penal charges must be separate, cannot be capitalised and cannot be added as penal interest."),
        ],
        form=("Form INT-H: Half-yearly statement on lending rates", [
            ("Name of the RE", "Text"), ("Half year ending", "DD-MM-YYYY"), ("Share of floating rate loans linked to external benchmark (per cent)", "Percent"),
            ("Weighted average spread over benchmark (bps)", "Number"), ("Borrowers who switched to fixed rate", "Number"), ("Penal charges collected (Rs crore)", "Amount"),
            ("Complaints on interest rate reset", "Number"),
        ]),
    ),
]
