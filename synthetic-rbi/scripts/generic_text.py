"""Shared paragraph banks. Each entry is a list of alternative wordings; the
generator picks one per document with a seeded random choice. Placeholders:
{topic} topic name, {short} topic code, {md} short MD title, {re} 'RE' wording."""

PREAMBLE = [
    "In exercise of the powers conferred by {powers}, the Reserve Bank of India, being satisfied that it is necessary and expedient in the public interest to do so, hereby issues the Directions hereinafter specified.",
    "The Reserve Bank of India, having considered it necessary in the public interest and being satisfied that, for the purpose of enabling it to regulate the financial system to the advantage of the country, it is necessary to issue the Directions, and in exercise of the powers conferred by {powers}, hereby issues the Directions hereinafter specified.",
]

GOVERNANCE = [
    ["Every RE shall put in place a policy on {topic}, approved by its Board of Directors, which shall be reviewed at least once a year and whenever there is a material change in the regulatory framework or in the business model of the RE.",
     "The Board of every RE shall approve a comprehensive policy covering all aspects of {topic} dealt with in these Directions. The policy shall be reviewed annually and the date of the last review shall be recorded in the minutes of the Board meeting."],
    ["The policy shall clearly lay down the roles and responsibilities of the Board, the committees of the Board and the senior management, and shall specify the reporting lines for the functions that carry out the activities covered by these Directions.",
     "The policy shall assign ownership for each requirement under these Directions to a designated function and an identified official, and shall specify the escalation matrix in case of non-compliance."],
    ["The senior management shall be responsible for the implementation of the policy and shall place a report on compliance with these Directions before the Board, or a committee of the Board, at least once every half year.",
     "A compliance report covering all requirements of these Directions shall be placed before the Audit Committee of the Board at quarterly intervals, highlighting deviations, their root causes and the corrective action taken."],
    ["REs shall ensure that adequate resources, including trained staff and suitable technology systems, are deployed to meet the requirements of these Directions. Training programmes for staff in the relevant functions shall be conducted at least once a year.",
     "Staff dealing with matters covered by these Directions shall be given periodic training, and the RE shall maintain a record of training conducted and the staff covered. New staff shall be trained within three months of joining the function."],
    ["Where an RE is part of a group, the group-wide policy shall be consistent with these Directions, and the RE shall ensure that no group entity carries out an activity on its behalf in a manner that would be impermissible for the RE itself.",
     "REs that are part of a financial conglomerate shall ensure that intra-group arrangements relating to {topic} are documented, conducted at arm's length and reported to the Board annually."],
]

CUSTOMER = [
    ["REs shall make available to customers, in a clear and transparent manner and in the language understood by the customer, all information relevant to the products and services covered by these Directions, including all charges, fees and the grievance redressal mechanism.",
     "All material information relating to the products and services covered by these Directions, including the applicable charges and the procedure for lodging complaints, shall be displayed on the RE's website, in its mobile application and at its branches."],
    ["No charge shall be levied on the customer which has not been explicitly disclosed upfront. Any change in charges shall be communicated to the customer at least 30 days in advance through the registered mobile number or email.",
     "REs shall not levy any fee or charge that has not been disclosed to the customer at the time of entering into the relationship. Revisions in charges shall be notified to customers not less than one month before they take effect."],
    ["REs shall ensure that the customer's consent is obtained explicitly and recorded in an auditable manner for every material action taken on behalf of the customer, and that the customer is able to withdraw such consent through a simple process.",
     "Explicit and verifiable consent of the customer shall be obtained before collecting, using or sharing the customer's information for any purpose other than the one for which it was originally collected."],
    ["Complaints relating to matters covered by these Directions shall be handled in accordance with the grievance redressal framework of the RE, and a customer who is not satisfied with the resolution may approach the RBI Ombudsman under the Integrated Ombudsman Scheme.",
     "The RE shall resolve complaints arising out of these Directions within the time limits laid down in its grievance redressal policy, and shall inform the customer of the option to approach the RBI Ombudsman if the complaint is not resolved."],
]

CONTROL = [
    ["The internal audit function of the RE shall review compliance with these Directions as part of its risk-based internal audit plan, and the observations shall be placed before the Audit Committee of the Board along with the status of rectification.",
     "Compliance with these Directions shall form part of the scope of the RE's internal audit and concurrent audit, and major findings shall be reported to the Audit Committee of the Board within one month of the completion of the audit."],
    ["The Chief Compliance Officer shall include the requirements of these Directions in the compliance testing programme of the RE and shall report instances of non-compliance to the Board or its committee.",
     "The compliance function shall maintain a register of all requirements under these Directions and shall test compliance at least once a year, reporting the results to the Board."],
    ["REs shall maintain records relating to compliance with these Directions in a manner that enables easy retrieval, and such records shall be made available to the Reserve Bank during supervisory examinations or whenever called for.",
     "All records and documents relating to compliance with these Directions shall be preserved in a retrievable form and produced before the Reserve Bank or its authorised officials on demand."],
    ["Where any activity covered by these Directions is outsourced, the RE shall remain responsible for compliance and shall ensure that the service provider is subject to the same level of controls and audit as would apply if the activity were carried out by the RE itself.",
     "Outsourcing of any activity covered by these Directions shall not diminish the obligations of the RE, and the outsourcing agreement shall provide for the right of the Reserve Bank to inspect the service provider."],
]

REPORTING = [
    "REs shall furnish the return in {form_name} at Annex I to the Reserve Bank through the Central Information Management System (CIMS) within {days} days from the end of the reporting period.",
    "The return shall be certified by an official not below the rank of General Manager or equivalent, and any revision to a return already submitted shall be made only with the prior approval of the Reserve Bank.",
    "In case of any inability to submit the return within the prescribed time, the RE shall inform the Reserve Bank in advance, giving the reasons for the delay and the expected date of submission.",
    "The Reserve Bank may, from time to time, call for any other information relating to compliance with these Directions, and the RE shall furnish such information within the time specified.",
]

PENAL = [
    "Any contravention of these Directions or default in complying with them shall attract penal action under {penal_law}.",
    "The Reserve Bank may also take such other supervisory action as it considers appropriate, including restrictions on the business of the RE, depending on the nature and gravity of the contravention.",
    "Imposition of a penalty shall not preclude the Reserve Bank from initiating any other action against the RE under the relevant statutes.",
]

CIRC_OBS = [
    "During the course of supervisory examinations, it has been observed that some REs have not fully implemented the requirements relating to {section}, resulting in inconsistent practices across the industry and avoidable customer grievances.",
    "The Reserve Bank has received a number of complaints and supervisory observations indicating gaps in the implementation of the instructions on {section}. It is therefore necessary to provide further clarity and strengthen the framework.",
    "A review of the implementation of the instructions on {section} has revealed that practices vary widely across REs. To bring about uniformity and to protect the interests of customers, the following additional instructions are issued.",
]

AMEND_WHY = [
    "The amendments are being made on a review of the experience gained in the implementation of the Directions, and having regard to the feedback received from REs, industry associations and other stakeholders.",
    "The revisions have been made to align the Directions with developments in the market, technological changes and the observations made during supervisory examinations.",
    "Based on a review of the regulatory framework and with a view to strengthening customer protection and risk management, it has been decided to amend the Directions as under.",
]

TRANSITION = [
    "Accounts, arrangements or transactions entered into before the date of coming into force of these amendments shall be governed by the existing instructions until their renewal, closure or completion, whichever is earlier.",
    "REs shall complete all changes required in their policies, systems and processes before the effective date, and shall place a report on readiness before the Board not later than one month before the effective date.",
    "Any query relating to these instructions may be addressed to the Chief General Manager-in-Charge of the issuing department, by email to the address notified on the Reserve Bank's website for this purpose.",
]

GENERIC_DEFS = [
    ("Board", "the Board of Directors of the RE, or a committee of the Board to which powers have been delegated, and in the case of a co-operative bank includes the Board of Management where constituted."),
    ("Regulated Entity (RE)", "an entity to which these Directions apply, as specified in the paragraph on applicability."),
    ("Senior Management", "the officials of the RE one level below the Chief Executive Officer, including the heads of the functions responsible for compliance, risk and audit."),
]

GENERIC_FAQ = [
    ("Do these Directions apply to Regional Rural Banks?", "No. Unless specifically stated, these Directions do not apply to Regional Rural Banks, which are governed by separate instructions."),
    ("Will a separate circular be issued for co-operative banks?", "No. The Directions apply to the co-operative banks listed in the paragraph on applicability, to the extent specified."),
    ("Can an RE adopt stricter standards than those in the Directions?", "Yes. The Directions lay down the minimum requirements. An RE may adopt more stringent standards with the approval of its Board."),
    ("Who should be contacted for clarifications?", "Queries may be addressed to the issuing department of the Reserve Bank. Clarifications of general interest are published as FAQs."),
    ("Are existing arrangements to be modified immediately?", "Existing arrangements are governed by the transitional provisions in the Directions. New arrangements must comply from the effective date."),
    ("Is Board approval required for the policy?", "Yes. The policy required under the Directions must be approved by the Board and reviewed at the intervals specified."),
]

OLD_SUBJECTS = [
    "Guidelines on {topic}", "{topic} - Clarifications", "{topic} - Revised instructions", "Review of instructions on {topic}",
    "{topic} - Reporting requirements", "{topic} - Extension of timeline", "{topic} - Applicability to co-operative banks",
    "{topic} - Customer protection measures", "{topic} - Use of technology", "{topic} - Operational guidelines",
]

RISK = [
    ["REs shall identify, assess, monitor and mitigate the risks arising from activities covered by these Directions as part of their enterprise-wide risk management framework, and shall document the risk assessment at least once a year.",
     "The risk management function of the RE shall carry out an annual assessment of the risks arising from {topic}, covering operational, compliance, conduct and reputational risks, and place it before the Risk Management Committee of the Board."],
    ["Key risk indicators relevant to {topic} shall be defined, with thresholds approved by the Risk Management Committee, and breaches of the thresholds shall be escalated to the Chief Risk Officer within two working days.",
     "The RE shall maintain a set of key risk indicators for the activities covered by these Directions, and any breach of the approved tolerance levels shall be reported to senior management and, where material, to the Board."],
    ["New products, processes or channels relating to {topic} shall be launched only after approval by a product approval committee that includes the heads of the risk and compliance functions.",
     "Before introducing any new product or delivery channel covered by these Directions, the RE shall undertake a risk assessment and obtain the approval of the product approval committee."],
    ["Stress testing and scenario analysis shall be carried out periodically to assess the impact of adverse events on the activities covered by these Directions, and the results shall inform the risk appetite of the RE.",
     "REs shall test the resilience of their processes under these Directions to plausible adverse scenarios, including technology failure and the failure of key service providers, at least once a year."],
]

TECH = [
    ["The information systems supporting the activities covered by these Directions shall have adequate access controls, maker-checker arrangements and audit trails, so that every transaction and change can be traced to the person who made it.",
     "All systems used for activities under these Directions shall maintain a complete audit trail. Access shall be granted on a need-to-know basis and reviewed at least once a quarter."],
    ["Customer data collected for the purposes of these Directions shall be stored securely, encrypted in transit and at rest, and shall not be shared with any third party except as permitted under law or with the explicit consent of the customer.",
     "REs shall ensure that customer data is protected against unauthorised access, alteration and loss, and that data is shared with third parties only where required by law or with the customer's explicit consent."],
    ["Where automated decision-making or models are used, the RE shall document the logic of the model, validate it independently before use and at least once a year thereafter, and ensure that the outcome can be explained to the customer.",
     "Models and algorithms used in activities under these Directions shall be subject to independent validation, periodic back-testing and governance by a committee that includes the risk function."],
    ["System changes required for compliance with these Directions shall be tested in a non-production environment and approved by the compliance function before deployment.",
     "No change to a system supporting these Directions shall be moved to production without testing, documented user acceptance and sign-off from the compliance function."],
]

RECORDS = [
    ["REs shall maintain records of all transactions, approvals, customer communications and reports relating to these Directions for a period of not less than eight years, or such longer period as may be required under any other law.",
     "All records relating to activities under these Directions shall be preserved for at least eight years from the date of the transaction or the closure of the relationship, whichever is later."],
    ["Records may be maintained in electronic form, provided they are stored in a manner that ensures integrity, prevents alteration and allows retrieval within a reasonable time.",
     "Electronic records shall be stored with adequate safeguards against tampering and shall be capable of being retrieved and produced within two working days of a request."],
    ["The RE shall designate an official responsible for the maintenance of records under these Directions and shall review the record-keeping arrangements as part of the annual internal audit.",
     "Responsibility for record keeping under these Directions shall be assigned to a designated official, and the arrangements shall be reviewed by internal audit every year."],
]

SUPERVISION = [
    "The Reserve Bank shall assess compliance with these Directions as part of its supervisory process, and may call for any information or documents from the RE for this purpose.",
    "Where the Reserve Bank observes that an RE has not complied with these Directions, it may direct the RE to take corrective action within a specified time and may also restrict the activities of the RE until compliance is achieved.",
    "The Reserve Bank may, on an application made by an RE, and for reasons to be recorded in writing, grant exemption from any provision of these Directions for a specified period and subject to such conditions as it may impose.",
    "The Reserve Bank may, for the purpose of giving effect to these Directions or to remove any difficulty in their implementation, issue clarifications from time to time. Such clarifications shall form part of these Directions.",
]

MORE_FAQ = [
    ("Do the Directions apply to branches of the RE outside India?", "The Directions apply to the operations of the RE in India. Overseas branches shall follow host country requirements, and where these are less stringent, the Directions shall apply to the extent permitted by local laws."),
    ("Can the Board delegate approval of the policy?", "The Board may delegate review of operational procedures to a committee, but the policy itself must be approved by the Board."),
    ("What is the penalty for non-compliance?", "Non-compliance attracts penal action under the relevant statute, apart from supervisory action as the Reserve Bank considers appropriate."),
    ("Is a separate report to be sent to the Reserve Bank on implementation?", "No separate report is required unless specified. Compliance is assessed during supervisory examination and through the returns prescribed."),
    ("Can an RE rely on a service provider for compliance?", "An RE may use service providers, but responsibility for compliance remains with the RE."),
    ("Do the Directions override contracts already signed?", "Existing contracts are governed by the transitional provisions. They must be brought in line with the Directions on renewal or within the time specified."),
    ("Should customers be informed of changes made due to the Directions?", "Yes. Customers must be informed of material changes in terms, charges or processes in advance, through the registered mobile number or email."),
    ("Are co-operative banks required to set up all the committees mentioned?", "Co-operative banks may assign the functions of the committees to existing committees of the Board, with the approval of the Board."),
]

COMMENT_RESP = [
    "Some respondents suggested retaining the existing {label} of {old}, citing implementation costs. On examination, it has been decided to prescribe {new}, as the change is necessary to address the risks observed and the implementation timeline gives adequate time for system changes.",
    "A few respondents sought a longer transition period for moving to the revised {label}. The effective date has been fixed after taking into account these comments, and the revised requirement of {new} shall apply from that date.",
    "Respondents generally supported the revision of the {label} from {old} to {new}. Requests for exemptions for smaller entities have not been accepted, as the requirement relates to customer protection and should apply uniformly.",
]
