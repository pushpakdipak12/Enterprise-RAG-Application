"""Topic definitions, part B. All content is fictional and synthetic."""
from topics_a import BANKS, NBFCS, AIFIS, PSOS, CICS, F

TOPICS_B = [
    # ------------------------------------------------------------------ PSL
    dict(
        code="PSL", name="Priority Sector Lending",
        md_title="Priority Sector Lending - Targets and Classification Directions",
        dept="FIDD", dept_name="Financial Inclusion and Development Department", div="CO.Plan.BC", file="04.09.01",
        addressees=BANKS[:2] + ["All Primary (Urban) Co-operative Banks other than Salary Earners' Banks"], applies=["SCB", "SFB", "UCB"],
        tier="general", related=["CLM", "INT"], pr_kind="data",
        facts=dict(
            psl_total=F("overall priority sector target for domestic commercial banks (share of ANBC)", "pct", [40, 40, 40, 40, 42], "min"),
            psl_sfb=F("overall priority sector target for Small Finance Banks (share of ANBC)", "pct", [75, 75, 60, 60, 60], "min"),
            agri=F("agriculture sub-target (share of ANBC)", "pct", [18, 18, 18, 18, 18], "min"),
            smf=F("small and marginal farmers sub-target (share of ANBC)", "pct", [9, 10, 10, 10, 10], "min"),
            weaker=F("weaker sections sub-target (share of ANBC)", "pct", [11, 12, 12, 12, 12], "min"),
            micro=F("micro enterprises sub-target (share of ANBC)", "pct", [7.5, 7.5, 7.5, 7.5, 7.5], "min"),
            house_metro=F("housing loan limit for priority sector classification in metropolitan centres", "lakh", [35, 35, 50, 50, 60], "max"),
            edu=F("education loan limit for priority sector classification", "lakh", [20, 20, 25, 25, 25], "max"),
        ),
        defs=[
            ("Adjusted Net Bank Credit (ANBC)", "Net Bank Credit plus investments made by banks in non-SLR bonds held in the HTM category, computed as on the corresponding date of the preceding year."),
            ("Credit Equivalent of Off-Balance Sheet Exposures (CEOBE)", "the credit equivalent of off-balance sheet exposures, used where it is higher than ANBC for computation of targets."),
            ("Priority Sector Lending Certificates (PSLCs)", "tradable certificates against priority sector loans, enabling banks to achieve targets by purchasing certificates from banks with surplus."),
            ("Small and Marginal Farmers", "farmers with landholding of up to 2 hectares, including landless agricultural labourers, tenant farmers, oral lessees and sharecroppers."),
            ("Weaker Sections", "eligible beneficiaries including small and marginal farmers, artisans, beneficiaries of government sponsored schemes, scheduled castes and scheduled tribes, and women beneficiaries up to specified limits."),
        ],
        sections=[
            ("Targets and Sub-targets", [
                "Domestic commercial banks and foreign banks with 20 branches and above shall achieve an overall priority sector target of {psl_total} of ANBC or CEOBE, whichever is higher. Small Finance Banks shall achieve {psl_sfb} of ANBC.",
                "Within the overall target, banks shall achieve an agriculture sub-target of {agri}, of which lending to small and marginal farmers shall be {smf}, and a micro enterprises sub-target of {micro}.",
                "Lending to weaker sections shall be not less than {weaker} of ANBC or CEOBE, whichever is higher. The achievement shall be computed on the basis of the average of priority sector achievement at the end of each quarter of the financial year.",
            ]),
            ("Categories of Priority Sector", [
                "The categories under priority sector are agriculture, micro, small and medium enterprises, export credit, education, housing, social infrastructure, renewable energy and others. Loans to individuals for education, including vocational courses, up to {edu} shall be eligible.",
                "Loans to individuals up to {house_metro} in metropolitan centres with population of ten lakh and above, provided the overall cost of the dwelling unit does not exceed 1.2 times the loan limit, shall be eligible for classification under housing.",
            ]),
            ("Shortfall and Contribution to RIDF", [
                "Banks having any shortfall in lending to the priority sector target or sub-targets shall be allocated amounts for contribution to the Rural Infrastructure Development Fund established with NABARD and other funds as decided by the Reserve Bank.",
                "The interest rate on such deposits shall be lower of the Bank Rate or the rate fixed by the Reserve Bank, reduced by a spread inversely related to the extent of shortfall.",
            ]),
            ("Monitoring and Reporting", [
                "Banks shall furnish data on priority sector advances at quarterly and annual intervals in the formats at Annex I. Data shall be submitted within 15 days from the end of each quarter.",
                "A bank may purchase PSLCs to make up a shortfall, and the purchase shall count towards achievement only in the financial year in which it is purchased.",
            ]),
        ],
        faq=[
            ("What is the overall priority sector target?", "{psl_total} of ANBC or CEOBE, whichever is higher, for domestic banks. Small Finance Banks have a target of {psl_sfb}."),
            ("What is the target for small and marginal farmers?", "{smf} of ANBC or CEOBE, within the agriculture sub-target of {agri}."),
            ("What is the housing loan limit in metro cities for priority sector?", "Loans up to {house_metro} in metropolitan centres qualify, if the dwelling cost does not exceed 1.2 times the limit."),
            ("Up to what amount do education loans qualify?", "Education loans up to {edu} qualify."),
            ("Can PSLCs be used to cover a shortfall?", "Yes, PSLCs purchased in a financial year count towards achievement in that year."),
        ],
        form=("Form PSL-Q: Quarterly priority sector return", [
            ("Name of the bank", "Text"), ("Quarter ending", "DD-MM-YYYY"), ("ANBC (Rs crore)", "Amount"), ("Total priority sector advances (Rs crore)", "Amount"),
            ("Agriculture (Rs crore)", "Amount"), ("Small and marginal farmers (Rs crore)", "Amount"), ("Micro enterprises (Rs crore)", "Amount"),
            ("Weaker sections (Rs crore)", "Amount"), ("PSLCs purchased (Rs crore)", "Amount"), ("PSLCs sold (Rs crore)", "Amount"),
        ]),
    ),
    # ------------------------------------------------------------------ DATA
    dict(
        code="DATA", name="Storage of Payment System Data",
        md_title="Storage of Payment System Data Directions",
        dept="DPSS", dept_name="Department of Payment and Settlement Systems", div="PD", file="02.14.003",
        addressees=PSOS + BANKS, applies=["SCB", "SFB", "PB", "UCB", "NBFC"],
        tier="general", related=["UPI", "PPI", "PA", "CSITE"], pr_kind=None,
        facts=dict(
            abroad=F("time within which payment data processed abroad must be deleted from foreign systems and brought back to India", "text", ["one business day or 24 hours from payment processing, whichever is earlier", "one business day or 24 hours from payment processing, whichever is earlier", "24 hours from payment processing", "24 hours from payment processing", "12 hours from payment processing"]),
            sar=F("frequency of System Audit Report on data storage by a CERT-In empanelled auditor", "text", ["once a year", "once a year", "once a year", "once a year", "once a year"]),
            sar_due=F("time to submit the System Audit Report after the end of the financial year", "months", [3, 3, 2, 2, 2], "max"),
            breach=F("time to report unauthorised access to stored payment data to the Reserve Bank", "hours", [None, 6, 6, 6, 2], "max"),
        ),
        defs=[
            ("Payment Data", "end-to-end transaction details and information pertaining to the payment or settlement transaction, gathered, transmitted or processed as part of a payment message or instruction."),
            ("Payment System Operator (PSO)", "an entity authorised under the Payment and Settlement Systems Act, 2007 to operate a payment system."),
            ("System Audit Report (SAR)", "a report by a CERT-In empanelled auditor certifying compliance with the data storage requirements."),
        ],
        sections=[
            ("Storage of Data in India", [
                "All system providers shall ensure that the entire data relating to payment systems operated by them is stored in a system only in India. This data shall include the full end-to-end transaction details, information collected, carried or processed as part of the message or payment instruction.",
                "For the foreign leg of a cross-border transaction, a copy of the domestic component may be stored abroad, if required. Where processing is done abroad, the data shall be deleted from the systems abroad and brought back to India not later than {abroad}.",
            ]),
            ("System Audit", [
                "System providers shall get a System Audit Report conducted {sar} by a CERT-In empanelled auditor certifying completion of the requirement, and submit it to the Reserve Bank within {sar_due} of the end of the financial year.",
                "The SAR shall be approved by the Board of the system provider before submission, and shall cover data flow diagrams, the location of primary and back-up storage, and access controls.",
            ]),
            ("Access and Security", [
                "Data stored in India may be accessed by the Reserve Bank, other law enforcement agencies and regulators, as and when required. System providers shall maintain an access log of all such requests.",
                "Unauthorised access to payment data stored in India shall be reported to the Reserve Bank within {breach} of detection, along with the steps taken to contain the breach.",
            ]),
        ],
        faq=[
            ("Can payment data be stored outside India?", "No. The entire payment data must be stored only in India. Data processed abroad must be deleted and brought back within {abroad}."),
            ("Who conducts the System Audit?", "A CERT-In empanelled auditor, {sar}. The report is due within {sar_due} of the end of the financial year."),
            ("Does the requirement apply to the foreign leg of a cross-border transaction?", "A copy of the domestic component may be stored abroad for the foreign leg, if required."),
        ],
        form=("Form DS-A: Annual certificate on storage of payment data", [
            ("Name of the system provider", "Text"), ("Financial year", "YYYY-YY"), ("Location of primary data centre", "Text"), ("Location of disaster recovery site", "Text"),
            ("Whether any data processed abroad", "Yes/No"), ("Average time to delete data abroad (hours)", "Number"), ("Name of CERT-In empanelled auditor", "Text"),
            ("Date of Board approval of SAR", "DD-MM-YYYY"),
        ]),
    ),
    # ------------------------------------------------------------------ GRV
    dict(
        code="GRV", name="Internal Ombudsman and Customer Grievance Redressal",
        md_title="Internal Ombudsman and Grievance Redressal Directions",
        dept="CEPD", dept_name="Consumer Education and Protection Department", div="PRD", file="13.01.001",
        addressees=BANKS + NBFCS + ["All non-bank System Participants"], applies=["SCB", "SFB", "PB", "UCB", "NBFC"],
        tier="general", related=["DL", "UPI", "CC", "FPC"], pr_kind="data",
        facts=dict(
            io_escalate=F("time after which a partly or wholly rejected complaint must be escalated to the Internal Ombudsman", "days", [20, 20, 20, 14, 14], "max"),
            re_resolve=F("time for the RE to resolve a complaint before the customer may approach the RBI Ombudsman", "days", [30, 30, 30, 30, 21], "max"),
            comp_cap=F("maximum compensation the RBI Ombudsman may award for consequential loss", "lakh", [20, 20, 30, 30, 30], "max"),
            mental=F("maximum compensation for loss of time, expenses and mental agony", "lakh", [1, 1, 3, 3, 3], "max"),
            io_branches=F("number of banking outlets above which a bank must appoint an Internal Ombudsman", "text", ["more than ten", "more than ten", "more than ten", "more than ten", "more than five"]),
            io_tenure=F("tenure of the Internal Ombudsman", "text", ["three to five years", "three to five years", "three to five years", "three to five years", "three to five years"]),
        ),
        defs=[
            ("Complaint", "a representation in writing or through other modes alleging deficiency in service on the part of an RE, and seeking relief."),
            ("Internal Ombudsman (IO)", "an official appointed by the RE to review complaints that are partly or wholly rejected by the RE, independent of the RE's grievance redressal machinery."),
            ("RBI Ombudsman", "an officer of the Reserve Bank appointed under the Integrated Ombudsman Scheme to deal with complaints against REs."),
            ("Deficiency in Service", "a shortcoming or an inadequacy in any financial service which the RE is required to provide statutorily or otherwise, which may or may not result in financial loss to the customer."),
        ],
        sections=[
            ("Grievance Redressal Mechanism", [
                "Every RE shall have a Board-approved grievance redressal policy, and shall display the name and contact details of the Principal Nodal Officer on its website and at all its outlets. Complaints shall be acknowledged within one working day.",
                "A customer may approach the RBI Ombudsman if the complaint is not resolved by the RE within {re_resolve} of its lodging, or if the customer is not satisfied with the reply.",
            ]),
            ("Internal Ombudsman", [
                "Banks with {io_branches} banking outlets in India, and NBFCs and non-bank system participants meeting the size criteria, shall appoint an Internal Ombudsman for a fixed tenure of {io_tenure}.",
                "All complaints that are partly or wholly rejected by the RE shall be escalated to the IO within {io_escalate} of receipt, before the final decision is conveyed to the complainant. The IO shall not handle complaints directly from the public.",
                "The IO shall be an official from outside the RE, or a retired official of another RE, with at least seven years of experience in banking, financial services or consumer protection.",
            ]),
            ("Awards and Compensation", [
                "The RBI Ombudsman may award compensation for consequential loss up to {comp_cap}, and up to {mental} for the loss of time, expenses incurred and harassment or mental anguish suffered by the complainant.",
                "The RE shall comply with an award within 30 days of receipt of acceptance by the complainant, and shall report compliance to the Ombudsman.",
            ]),
            ("Root Cause Analysis", [
                "REs shall carry out root cause analysis of complaints at least once a quarter, identify recurring deficiencies, and place the analysis before the Customer Service Committee of the Board.",
                "The annual report of the RE shall disclose the number of complaints received, the number escalated to the IO, the number of Ombudsman awards and the top five grounds of complaints.",
            ]),
        ],
        faq=[
            ("When can a customer approach the RBI Ombudsman?", "If the RE does not resolve the complaint within {re_resolve}, or if the customer is not satisfied with the reply."),
            ("Which complaints go to the Internal Ombudsman?", "All complaints partly or wholly rejected by the RE, escalated within {io_escalate} of receipt."),
            ("What compensation can the Ombudsman award?", "Up to {comp_cap} for consequential loss and up to {mental} for loss of time, expenses and mental agony."),
            ("Which banks must appoint an Internal Ombudsman?", "Banks with {io_branches} banking outlets in India."),
            ("Can a customer complain directly to the Internal Ombudsman?", "No. The IO only reviews complaints escalated by the RE."),
        ],
        form=("Form GR-Q: Quarterly statement on customer complaints", [
            ("Name of the RE", "Text"), ("Quarter ending", "DD-MM-YYYY"), ("Complaints pending at the start", "Number"), ("Complaints received", "Number"),
            ("Complaints resolved within 30 days", "Number"), ("Complaints escalated to IO", "Number"), ("IO decisions reversing the RE", "Number"),
            ("Complaints taken to RBI Ombudsman", "Number"), ("Compensation paid (Rs)", "Amount"), ("Top grounds of complaint", "Text"),
        ]),
    ),
    # ------------------------------------------------------------------ CLM
    dict(
        code="CLM", name="Co-Lending Arrangements",
        md_title="Co-Lending Arrangements Directions",
        dept="DoR", dept_name="Department of Regulation", div="STR", file="04.09.01",
        addressees=BANKS[:2] + NBFCS + AIFIS, applies=["SCB", "SFB", "NBFC"],
        tier="general", related=["PSL", "DL", "NBFC"], pr_kind=None,
        facts=dict(
            min_share=F("minimum share of each loan to be retained by the originating RE", "pct", [20, 20, 10, 10, 10], "min"),
            settle=F("time within which the partner RE must take its share into its books", "days", [30, 30, 15, 15, 7], "max"),
            dlg_cl=F("cap on default loss guarantee by the originating RE in a co-lending arrangement", "pct", [None, None, 5, 5, 5], "max"),
            disclose=F("frequency of disclosure of co-lending portfolio on the website", "text", ["annually", "annually", "quarterly", "quarterly", "quarterly"]),
        ),
        defs=[
            ("Co-Lending Arrangement", "an arrangement under which two REs jointly sanction and disburse loans to borrowers, sharing risk and reward as agreed in a Master Agreement."),
            ("Originating RE", "the RE that sources the loan and retains a share of it on its books."),
            ("Partner RE", "the RE that takes its share of the loan originated by the Originating RE into its books."),
            ("Escrow Account", "a no-lien account maintained for pooling of disbursements and repayments under the co-lending arrangement."),
        ],
        sections=[
            ("Scope and Master Agreement", [
                "REs may enter into co-lending arrangements under a Board-approved policy and a Master Agreement that specifies the terms of selection of borrowers, the share of each RE, the manner of appropriation of repayments and the grievance redressal mechanism.",
                "The originating RE shall retain a minimum of {min_share} of each individual loan on its books. The partner RE shall take its share of the loan into its books within {settle} of disbursement by the originating RE.",
            ]),
            ("Escrow and Fund Flows", [
                "All transactions, including disbursements and repayments, shall be routed through an escrow account with a bank which is not a party to the arrangement, to avoid inter-mingling of funds.",
                "The originating RE may provide a default loss guarantee up to {dlg_cl} of the co-lent portfolio, subject to the conditions applicable to DLG arrangements under the digital lending framework.",
            ]),
            ("Customer Interface and Disclosure", [
                "The originating RE shall be the single point of interface for the customer. The loan agreement shall disclose the names of both REs and their respective shares, and the blended interest rate charged.",
                "REs shall disclose the co-lending portfolio, the names of partners and the share of loans co-lent on their websites {disclose}.",
            ]),
            ("Asset Classification", [
                "Each RE shall apply its own asset classification and provisioning norms to its share of the loan. However, if the loan becomes overdue in the books of one RE, the borrower-level classification shall apply across both REs.",
                "Loans co-lent under priority sector categories shall be eligible for classification by the bank to the extent of its share, subject to the borrower meeting the eligibility criteria.",
            ]),
        ],
        faq=[
            ("What minimum share must the originating RE keep?", "At least {min_share} of each individual loan."),
            ("Within what time must the partner RE take its share?", "Within {settle} of disbursement by the originating RE."),
            ("Can the originating RE give a default loss guarantee?", "Only up to {dlg_cl} of the co-lent portfolio, under the DLG conditions."),
            ("Who does the borrower deal with?", "The originating RE is the single point of interface for the borrower."),
        ],
        form=("Form CL-Q: Quarterly return on co-lending", [
            ("Name of the RE", "Text"), ("Quarter ending", "DD-MM-YYYY"), ("Number of co-lending partners", "Number"), ("Loans co-lent (number)", "Number"),
            ("Loans co-lent (Rs crore)", "Amount"), ("Own share (Rs crore)", "Amount"), ("DLG cover provided (Rs crore)", "Amount"), ("Overdue loans (Rs crore)", "Amount"),
        ]),
    ),
    # ------------------------------------------------------------------ CC
    dict(
        code="CC", name="Credit Card and Debit Card Issuance and Conduct",
        md_title="Credit Card and Debit Card - Issuance and Conduct Directions",
        dept="DoR", dept_name="Department of Regulation", div="AUT", file="24.01.041",
        addressees=BANKS[:2] + BANKS[3:] + NBFCS, applies=["SCB", "SFB", "UCB", "NBFC"],
        tier="general", related=["FPC", "CIC", "GRV", "INT"], pr_kind="penalty",
        facts=dict(
            close_days=F("time to process a request for closure of a credit card", "wdays", [7, 7, 7, 7, 5], "max"),
            close_pen=F("penalty payable to the cardholder per day of delay in closing a card", "rs", [500, 500, 500, 500, 500], "min"),
            activate=F("time after which an unactivated card must be closed after seeking consent", "days", [30, 30, 30, 30, 30], "max"),
            unsolicited=F("refund for charges on an unsolicited card", "text", ["twice the charges", "twice the charges", "twice the charges", "twice the charges", "three times the charges"]),
            billing=F("number of times a cardholder may change the billing cycle", "text", ["at least once", "at least once", "at least once", "at least once", "at least twice"]),
            limit_consent=F("time for which a credit limit increase offer remains valid without explicit consent", "text", ["not permitted", "not permitted", "not permitted", "not permitted", "not permitted"]),
            report_cic=F("time to report closure of a card to Credit Information Companies", "days", [30, 30, 30, 30, 15], "max"),
        ),
        defs=[
            ("Credit Card", "a physical or virtual payment instrument with a pre-approved revolving credit limit, used for purchase of goods and services or for cash advances."),
            ("Minimum Amount Due (MAD)", "the minimum amount payable by the cardholder by the due date, which shall be calculated so as not to result in negative amortisation."),
            ("Tokenisation", "replacement of actual card details with an alternate code called the token, unique for a combination of card, token requestor and device."),
            ("Card-on-File (CoF)", "card data stored by merchants or payment aggregators for facilitating future transactions."),
        ],
        sections=[
            ("Issue of Cards", [
                "Cards shall not be issued without the explicit consent of the applicant. If a card is issued without consent and billed, the issuer shall reverse the charges immediately and pay a penalty of {unsolicited} without demur.",
                "Where a card is not activated by the customer within {activate} from the date of issue, the issuer shall seek OTP-based consent for activation. If no consent is received, the card shall be closed without cost within seven working days.",
                "The issuer shall not unilaterally upgrade a card or enhance the credit limit. Explicit consent shall be taken each time; a limit increase without consent is {limit_consent}.",
            ]),
            ("Closure of Cards", [
                "Any request for closure of a credit card shall be honoured within {close_days} by the issuer, subject to payment of all dues. Failure to close the card within this time shall attract a penalty of {close_pen} per day of delay, payable to the customer.",
                "Upon closure, the issuer shall report the closure to all Credit Information Companies within {report_cic}. Any credit balance shall be transferred to the cardholder's bank account.",
            ]),
            ("Billing and Payment", [
                "Cardholders shall be provided a one-time option to modify the billing cycle as per their convenience; the option shall be available {billing}. Billing statements shall be sent at least 15 days before the payment due date.",
                "The Minimum Amount Due shall be calculated so as to cover all taxes, fees and charges and a portion of the principal, so that the outstanding does not grow even if the MAD is paid regularly.",
            ]),
            ("Card Tokenisation and Card-on-File", [
                "No entity other than the card issuer and card network shall store the actual card data. Merchants and payment aggregators shall use tokens for Card-on-File transactions, with explicit customer consent and an additional factor of authentication.",
                "Cardholders shall be given an option to view, de-register and manage their tokens through the issuer's app or internet banking.",
            ]),
        ],
        faq=[
            ("How quickly must a credit card be closed on request?", "Within {close_days}, subject to dues being paid. Otherwise the issuer pays {close_pen} per day of delay."),
            ("What if a card is issued without consent?", "The issuer must reverse the charges and pay a penalty of {unsolicited}."),
            ("What happens to a card that is not activated?", "After {activate}, the issuer must seek OTP consent; without consent, the card is closed at no cost."),
            ("Can a merchant store card numbers?", "No. Only issuers and networks may store card data. Merchants must use tokens."),
            ("When is a closed card reported to credit bureaus?", "Within {report_cic} of closure."),
        ],
        form=("Form CC-M: Monthly card statistics", [
            ("Name of the issuer", "Text"), ("Month", "MM-YYYY"), ("Credit cards outstanding", "Number"), ("Debit cards outstanding", "Number"),
            ("Cards closed on request", "Number"), ("Closure requests beyond time limit", "Number"), ("Penalty paid for delay (Rs)", "Amount"),
            ("Unsolicited card complaints", "Number"), ("Tokens issued", "Number"),
        ]),
    ),
    # ------------------------------------------------------------------ AA
    dict(
        code="AA", name="Account Aggregator Framework",
        md_title="Non-Banking Financial Company - Account Aggregator Directions",
        dept="DoR", dept_name="Department of Regulation", div="NBFC", file="03.10.119",
        addressees=NBFCS + BANKS[:3] + ["All Financial Information Providers and Financial Information Users"], applies=["SCB", "SFB", "PB", "NBFC"],
        tier="general", related=["DATA", "KYC", "CSITE"], pr_kind=None,
        facts=dict(
            aa_nof=F("minimum Net Owned Fund for an NBFC-AA", "crore", [2, 2, 2, 2, 5], "min"),
            revoke=F("time within which revocation of consent must take effect", "text", ["within 24 hours", "within 24 hours", "within one hour", "within one hour", "immediately"]),
            fip_time=F("time within which an FIP must share data after a valid request", "text", ["not specified", "within 10 seconds for online requests", "within 10 seconds for online requests", "within 10 seconds for online requests", "within 5 seconds for online requests"]),
            aa_griev=F("time for an AA to resolve a customer complaint", "days", [30, 30, 30, 30, 21], "max"),
            fiu_delete=F("time within which an FIU must delete data after the consent expires", "text", ["as per its policy", "as per its policy", "within 7 days of expiry", "within 7 days of expiry", "within 24 hours of expiry"]),
        ),
        defs=[
            ("Account Aggregator (AA)", "an NBFC that undertakes the business of retrieving or collecting financial information pertaining to its customer, as specified by the customer, and consolidating and presenting it to the customer or any other financial information user."),
            ("Financial Information Provider (FIP)", "a bank, NBFC, asset management company, depository, insurance company or pension fund that holds financial information of the customer."),
            ("Financial Information User (FIU)", "an entity registered with and regulated by a financial sector regulator that uses the financial information obtained through an AA."),
            ("Consent Artefact", "a machine-readable electronic document that specifies the parameters and scope of data sharing that a customer consents to."),
        ],
        sections=[
            ("Registration and Capital", [
                "No company shall commence the business of an AA without obtaining a certificate of registration from the Reserve Bank. An NBFC-AA shall have a Net Owned Fund of not less than {aa_nof}.",
                "An AA shall not undertake any other business, shall not support transactions by customers, and shall not store the financial information it transfers.",
            ]),
            ("Consent Framework", [
                "Financial information shall be shared only on the explicit consent of the customer, through a standardised consent artefact containing the identity of the customer, nature of information, purpose, recipients, consent creation and expiry date, and frequency of access.",
                "The customer may revoke consent at any time, and revocation shall take effect {revoke}. The AA shall provide the customer a dashboard of all consents given and their status.",
                "On receipt of a valid request, the FIP shall share the information {fip_time}. The FIU shall delete the data after expiry of consent {fiu_delete}, unless retention is required by law.",
            ]),
            ("Grievance Redressal and Security", [
                "An AA shall have a Board-approved grievance redressal policy and shall resolve customer complaints within {aa_griev}. The details of the grievance officer shall be displayed on its website and app.",
                "Data shall flow from the FIP to the FIU through the AA only in encrypted form, and the AA shall not be able to read the data. The AA's systems shall be audited annually by a CERT-In empanelled auditor.",
            ]),
        ],
        faq=[
            ("Can an AA store customer financial data?", "No. An AA transfers encrypted data and cannot read or store it."),
            ("How fast does revocation of consent take effect?", "Revocation takes effect {revoke}."),
            ("What is the NOF requirement for an AA?", "At least {aa_nof}."),
            ("When must the FIU delete the data?", "After expiry of consent, {fiu_delete}, unless the law requires retention."),
        ],
        form=("Form AA-Q: Quarterly return of Account Aggregators", [
            ("Name of the AA", "Text"), ("Quarter ending", "DD-MM-YYYY"), ("Customers registered", "Number"), ("Consent requests received", "Number"),
            ("Consents approved", "Number"), ("Consents revoked", "Number"), ("FIPs live", "Number"), ("FIUs live", "Number"), ("Complaints received / resolved", "Number"),
        ]),
    ),
    # ------------------------------------------------------------------ FPC
    dict(
        code="FPC", name="Fair Practices Code and Conduct of Recovery Agents",
        md_title="Fair Practices Code for Lenders Directions",
        dept="DoR", dept_name="Department of Regulation", div="CRE", file="13.03.00",
        addressees=BANKS + NBFCS + AIFIS, applies=["SCB", "SFB", "UCB", "NBFC"],
        tier="general", related=["DL", "INT", "GRV", "CC"], pr_kind="penalty",
        facts=dict(
            call_hours=F("hours within which recovery calls may be made to borrowers", "text", ["08:00 to 19:00 hours", "08:00 to 19:00 hours", "08:00 to 19:00 hours", "08:00 to 19:00 hours", "09:00 to 18:00 hours"]),
            agent_train=F("minimum training required for recovery agents", "text", ["100 hours", "100 hours", "100 hours, with IIBF certification", "100 hours, with IIBF certification", "100 hours, with IIBF certification"]),
            repossess=F("notice to the borrower before repossession of security", "days", [7, 7, 7, 7, 15], "min"),
            doc_return=F("time to return original property documents after full repayment", "days", [None, 30, 30, 30, 15], "max"),
            doc_comp=F("compensation payable per day of delay in returning property documents", "rs", [None, 5000, 5000, 5000, 5000], "min"),
            sanction_lang=F("language in which the sanction letter is to be provided", "text", ["English", "vernacular language or a language understood by the borrower", "vernacular language or a language understood by the borrower", "vernacular language or a language understood by the borrower", "vernacular language or a language understood by the borrower"]),
        ),
        defs=[
            ("Recovery Agent", "agencies engaged by the lender and their agents and employees who are engaged in the recovery of dues."),
            ("Fair Practices Code (FPC)", "the code of conduct adopted by the lender for dealings with borrowers, covering applications, appraisal, disbursal, post-disbursal supervision and recovery."),
            ("Sanction Letter", "the letter conveying the amount of loan sanctioned along with the terms and conditions, including the annualised rate of interest and method of application."),
        ],
        sections=[
            ("Loan Applications and Sanction", [
                "Loan application forms shall include necessary information which affects the interest of the borrower. The lender shall acknowledge receipt of all loan applications and indicate the time frame within which the application will be disposed of.",
                "The lender shall convey to the borrower in writing, in {sanction_lang}, the amount of loan sanctioned along with the terms and conditions including annualised rate of interest, and shall keep the acceptance on record.",
            ]),
            ("Recovery Practices", [
                "Lenders shall not resort to intimidation or harassment of any kind, either verbal or physical, against any person in their debt collection efforts. Recovery agents shall make calls only between {call_hours}, unless the borrower has authorised otherwise.",
                "Recovery agents shall undergo training of at least {agent_train} before being engaged. The lender shall provide the details of the recovery agency to the borrower and the agent shall carry a copy of the notice and the authorisation letter.",
                "Before repossession of any security, the lender shall give the borrower a notice of at least {repossess}, and shall make available a valuation of the asset and the manner of sale.",
            ]),
            ("Release of Property Documents", [
                "The lender shall release all original movable and immovable property documents and remove charges registered with any registry within {doc_return} after full repayment or settlement of the loan account.",
                "In case of delay, the lender shall compensate the borrower at the rate of {doc_comp} for each day of delay, and in case of loss of documents, shall assist the borrower in obtaining duplicate or certified copies.",
            ]),
        ],
        faq=[
            ("During what hours can recovery agents call?", "Only between {call_hours}, unless the borrower has agreed otherwise."),
            ("How soon must property documents be returned after closure?", "Within {doc_return} of full repayment, failing which {doc_comp} per day is payable."),
            ("Is notice required before repossession?", "Yes, at least {repossess}."),
            ("In what language should the sanction letter be?", "In {sanction_lang}."),
        ],
        form=("Form FPC-H: Half-yearly report on recovery practices", [
            ("Name of the lender", "Text"), ("Half year ending", "DD-MM-YYYY"), ("Recovery agencies engaged", "Number"), ("Agents trained and certified", "Number"),
            ("Complaints against recovery agents", "Number"), ("Agencies de-empanelled", "Number"), ("Property documents released late", "Number"), ("Compensation paid (Rs)", "Amount"),
        ]),
    ),
    # ------------------------------------------------------------------ CIC
    dict(
        code="CIC", name="Credit Information Reporting",
        md_title="Credit Information Reporting Directions",
        dept="DoR", dept_name="Department of Regulation", div="CIC", file="20.16.003",
        addressees=BANKS + NBFCS + AIFIS + CICS, applies=["SCB", "SFB", "UCB", "NBFC"],
        tier="general", related=["CC", "FRM", "DL"], pr_kind=None,
        facts=dict(
            submit=F("frequency of submission of credit information to CICs", "text", ["monthly", "fortnightly", "fortnightly", "weekly", "weekly"]),
            dispute=F("time for resolving a customer dispute on credit information", "days", [30, 30, 30, 21, 21], "max"),
            dispute_comp=F("compensation per day of delay in resolving a credit information dispute", "rs", [100, 100, 100, 100, 200], "min"),
            free_report=F("number of free full credit reports per calendar year", "text", ["one", "one", "one", "two", "two"]),
            default_alert=F("advance notice to the borrower before reporting a default", "days", [None, None, 7, 7, 7], "min"),
        ),
        defs=[
            ("Credit Information Company (CIC)", "a company registered under the Credit Information Companies (Regulation) Act, 2005."),
            ("Credit Institution (CI)", "a bank, NBFC, AIFI or other entity notified as a credit institution, which furnishes data to CICs."),
            ("Credit Score", "a numerical expression of a borrower's creditworthiness computed by a CIC on the basis of credit history."),
        ],
        sections=[
            ("Submission of Data", [
                "Credit institutions shall submit credit information of all borrowers to all CICs {submit}, or at such shorter intervals as mutually agreed. The data shall be in the uniform format prescribed by the Reserve Bank.",
                "CIs shall notify the borrower at least {default_alert} before reporting the borrower as a defaulter, giving the borrower an opportunity to clear the dues.",
            ]),
            ("Rights of Customers", [
                "CICs shall provide one free full credit report, including the credit score, to individuals {free_report} time(s) in a calendar year, through their websites, with authentication.",
                "CIs and CICs shall resolve a customer dispute on credit information within {dispute}. If not resolved, the customer shall be entitled to compensation of {dispute_comp} per day of delay.",
                "CICs shall send an SMS or email alert to the customer whenever the customer's credit information is accessed by a CI.",
            ]),
            ("Data Quality", [
                "CIs shall have a data quality index framework and shall rectify rejected records within seven days of receipt from the CIC. The data quality score shall be placed before the Board annually.",
                "CICs shall share the list of rejected records with the CIs within five days and shall maintain an audit trail of all corrections.",
            ]),
        ],
        faq=[
            ("How often must lenders send data to CICs?", "Credit information must be submitted {submit}."),
            ("How quickly must a credit report dispute be resolved?", "Within {dispute}; otherwise {dispute_comp} per day of delay is payable."),
            ("How many free credit reports can an individual get?", "{free_report} free full credit report(s) per calendar year from each CIC."),
            ("Will the borrower be told before being reported as a defaulter?", "Yes, at least {default_alert} before reporting."),
        ],
        form=("Form CI-M: Monthly data quality report", [
            ("Name of the CI", "Text"), ("Period", "MM-YYYY"), ("Records submitted", "Number"), ("Records rejected", "Number"), ("Records rectified", "Number"),
            ("Disputes received", "Number"), ("Disputes resolved within time", "Number"), ("Compensation paid (Rs)", "Amount"),
        ]),
    ),
    # ------------------------------------------------------------------ PA
    dict(
        code="PA", name="Payment Aggregators",
        md_title="Payment Aggregators Directions",
        dept="DPSS", dept_name="Department of Payment and Settlement Systems", div="PD", file="02.14.008",
        addressees=["All Payment Aggregators"] + BANKS[:2], applies=["SCB", "SFB", "NBFC"],
        tier="general", related=["KYC", "DATA", "CC", "CSITE"], pr_kind="launch",
        facts=dict(
            nw_entry=F("minimum net worth of a non-bank payment aggregator at the time of application", "crore", [15, 15, 15, 15, 25], "min"),
            nw_3=F("minimum net worth of a non-bank payment aggregator by the end of the third year", "crore", [25, 25, 25, 25, 50], "min"),
            settle_pa=F("settlement period for crediting merchants from the escrow account", "text", ["T+1", "T+1", "T+1", "T+1", "T+0"]),
            pa_cb=F("per-unit limit for import or export transactions by a cross-border payment aggregator", "lakh", [25, 25, 10, 10, 10], "max"),
            merchant_kyc=F("frequency of review of merchant due diligence for high-risk merchants", "text", ["once a year", "once a year", "once in six months", "once in six months", "once a quarter"]),
        ),
        defs=[
            ("Payment Aggregator (PA)", "an entity that facilitates e-commerce sites and merchants to accept various payment instruments from customers for completion of their payment obligations, without the merchants needing to create a separate payment integration system."),
            ("Payment Aggregator - Cross Border (PA-CB)", "an entity facilitating cross-border payment transactions for import and export of permissible goods and services in online mode."),
            ("Escrow Account", "the account maintained by a non-bank PA with a scheduled commercial bank for collection of payments and settlement to merchants."),
        ],
        sections=[
            ("Authorisation and Capital", [
                "Non-bank PAs shall obtain authorisation from the Reserve Bank. They shall have a net worth of {nw_entry} at the time of application and {nw_3} by the end of the third financial year of grant of authorisation.",
                "Banks providing PA services as part of their normal banking relationship do not require separate authorisation but shall comply with the technology and conduct requirements of these Directions.",
            ]),
            ("Escrow and Settlement", [
                "Amounts collected by the PA shall be kept in an escrow account with a scheduled commercial bank. Settlement with merchants shall be done on a {settle_pa} basis, where T is the date of charge or debit to the customer.",
                "The escrow account shall not be used for any purpose other than settlement and refunds, and no interest shall be paid by the bank on the balances, except as permitted for the core portion.",
            ]),
            ("Merchant On-boarding", [
                "PAs shall undertake background and antecedent checks of merchants and conduct customer due diligence as per the KYC Directions. Due diligence of high-risk merchants shall be reviewed {merchant_kyc}.",
                "PAs shall not store the card data of customers, and shall follow the card tokenisation framework for Card-on-File transactions.",
            ]),
            ("Cross-Border Payment Aggregation", [
                "A PA-CB shall facilitate import and export transactions of permissible goods and services with a per-unit value not exceeding {pa_cb}. The PA-CB shall maintain separate collection accounts for import and export transactions.",
                "The PA-CB shall report all cross-border transactions to the Reserve Bank in the format prescribed, and shall ensure that the purpose code is correctly captured for each transaction.",
            ]),
        ],
        faq=[
            ("What net worth does a non-bank PA need?", "{nw_entry} at application and {nw_3} by the end of the third financial year."),
            ("How soon must merchants be settled?", "On a {settle_pa} basis from the escrow account."),
            ("What is the per-unit limit for cross-border PAs?", "{pa_cb} per unit for import or export transactions."),
            ("Can a PA store customer card numbers?", "No. PAs must use tokens for Card-on-File transactions."),
        ],
        form=("Form PA-Q: Quarterly return of payment aggregators", [
            ("Name of the PA", "Text"), ("Quarter ending", "DD-MM-YYYY"), ("Merchants on-boarded", "Number"), ("High-risk merchants", "Number"),
            ("Transactions processed (number)", "Number"), ("Transactions processed (Rs crore)", "Amount"), ("Average settlement time (hours)", "Number"),
            ("Net worth (Rs crore)", "Amount"), ("Cross-border transactions (Rs crore)", "Amount"),
        ]),
    ),
]
