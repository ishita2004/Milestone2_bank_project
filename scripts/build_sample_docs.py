"""Generate the sample bank policy documents (PDF, DOCX, TXT) for the fictional Nimbus Retail Bank.

Run (needs fpdf2 + python-docx):
  docker run --rm -v "%cd%:/w" -w /w python:3.12-slim sh -c "pip install -q fpdf2==2.8.1 python-docx==1.1.2 && python scripts/build_sample_docs.py"
Outputs into sample-docs/ (5 core documents) and sample-docs/demo/ (1 document uploaded live during the demo).
"""
import os

from docx import Document
from fpdf import FPDF

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sample-docs")

SAVINGS = ("Nimbus Retail Bank - Savings Account Terms and Conditions (version 4.2, effective 1 April 2026)", [
    """1. Account variants
Nimbus Retail Bank offers two savings account variants. The Nimbus Classic Savings account requires a minimum average monthly balance (AMB) of INR 5,000 for branches in metro and urban areas, INR 2,500 for semi-urban branches and INR 1,000 for rural branches. The Nimbus Zero Balance Savings account has no minimum balance requirement but allows a maximum of 4 free cash withdrawals per month, including ATM withdrawals.

2. Opening an account
A Nimbus Classic Savings account can be opened with an initial deposit of INR 1,000. Applicants must be at least 18 years old; minors may hold an account operated by a guardian. Accounts are opened only after the bank has completed Know Your Customer (KYC) verification using an officially valid document such as Aadhaar, passport, voter ID or driving licence, together with a PAN card or Form 60.""",
    """3. Interest
Interest on savings balances is calculated daily on the end-of-day balance and credited quarterly, in March, June, September and December. The current interest rate is 2.75% per annum on balances up to INR 1,00,000 and 3.25% per annum on the portion of the balance above INR 1,00,000. Rates may be revised by the bank with 30 days' notice.

4. Non-maintenance of minimum balance
If the average monthly balance of a Nimbus Classic Savings account falls below the required minimum, a non-maintenance charge of 6% of the shortfall is levied, capped at INR 400 per month plus GST. The bank will notify the customer by SMS or e-mail before levying the charge, and the charge will never make the account balance negative.""",
    """5. Dormant and inoperative accounts
A savings account with no customer-initiated transaction for 24 consecutive months is classified as inoperative. Interest continues to be credited to inoperative accounts. An inoperative account can be reactivated free of charge by submitting updated KYC documents at any branch or through video KYC.

6. Nomination
Account holders are encouraged to register a nominee. Nomination can be added, changed or cancelled at any time through the mobile app or at a branch.

7. Closing the account
There is no closure charge if the account is closed within 14 days of opening. An account closed after 14 days but within one year of opening attracts a closure charge of INR 500 plus GST. There is no closure charge after one year. Closure requests can be submitted at any branch.""",
])

FEES = ("Nimbus Retail Bank - Schedule of Fees and Charges (retail customers, effective 1 April 2026)", [
    """Section A - Debit cards and ATM
Classic debit card annual fee: INR 199. Platinum debit card annual fee: INR 499. Replacement of a lost or damaged card: INR 250.
Foreign currency (overseas) card transactions, including online purchases in a foreign currency: a foreign currency mark-up of 3.5% of the transaction value.
Cash withdrawal at an ATM outside India: INR 150 per withdrawal plus the 3.5% foreign currency mark-up.
Other banks' ATMs in India: 3 free transactions per month in the six metro cities and 5 free transactions per month elsewhere; thereafter INR 21 per financial transaction and INR 10 per non-financial transaction.
Nimbus ATMs: unlimited free transactions.""",
    """Section B - Payments and cheques
NEFT, RTGS and IMPS payments made through internet or mobile banking: free of charge.
IMPS payments initiated at a branch: INR 5 for amounts up to INR 10,000 and INR 15 for amounts above INR 10,000.
Cheque returned unpaid for insufficient funds (cheque issued by the customer): INR 500 per cheque.
Return of an ECS/NACH mandate debit for insufficient funds: INR 300 per instance.
Stop-payment instruction: INR 100 per cheque (free through internet banking).
Duplicate physical statement: INR 100 per statement. E-statements are free.
SMS alerts: INR 15 per quarter.

Section C - General
All fees and charges are subject to GST at 18%. The bank gives at least 30 days' notice before increasing any charge.""",
])

LOAN_PAGES = [
    ("Nimbus Retail Bank - Personal Loan Eligibility Policy", [
        "1. Who can apply",
        "Salaried applicants aged 21 to 58 years, provided the loan is fully repaid before the applicant turns 60.",
        "Minimum net monthly income of INR 25,000 (INR 30,000 for applicants living in the six metro cities).",
        "At least 2 years of total work experience, including at least 1 year with the current employer.",
        "A credit score of 700 or above from a recognised credit bureau.",
        "Total EMIs, including the new loan, must not exceed 50% of net monthly income (fixed obligation to income ratio, FOIR).",
        "2. Loan amount and tenure",
        "Personal loans are available from INR 50,000 to INR 25,00,000 for a tenure of 12 to 60 months.",
        "Self-employed applicants must have at least 3 years of business continuity and are assessed using the last 2 years of income tax returns.",
    ]),
    ("Documents required", [
        "3. Documents required for a personal loan",
        "Identity proof: PAN card (mandatory) and Aadhaar card or passport.",
        "Address proof: Aadhaar, passport, or a utility bill not older than 3 months.",
        "Income proof (salaried): salary slips for the last 3 months, bank statements for the last 6 months, and Form 16 for the last 2 years.",
        "Income proof (self-employed): income tax returns for the last 2 years with computation of income, and audited financial statements.",
        "One recent passport-size photograph.",
        "4. Fees and prepayment",
        "Processing fee: up to 2% of the loan amount, minimum INR 1,999, plus GST.",
        "Part-prepayment is allowed after 12 EMIs have been paid. Foreclosure after 12 EMIs attracts a charge of 4% of the outstanding principal; there is no foreclosure charge on floating-rate loans.",
        "5. Decision",
        "Eligibility shown by any calculator or assistant is indicative only. Final credit decisions are made by the bank's credit team.",
    ]),
]

DISPUTE = """NIMBUS RETAIL BANK - CARD DISPUTE AND UNAUTHORISED TRANSACTION PROCEDURE
Document reference CD-07, effective 1 April 2026

Page 1
1. Report unauthorised transactions immediately
If you see a card transaction you did not make, block the card at once in the mobile app (Cards > Block card) or through the 24x7 phone banking line, and report the transaction.

2. Your liability for unauthorised electronic transactions
- Reported within 3 working days of receiving the bank's alert: zero liability - the full amount is refunded.
- Reported within 4 to 7 working days: your liability is limited to the transaction value or INR 10,000 (savings accounts) / INR 25,000 (current accounts), whichever is lower.
- Reported after 7 working days: liability is decided under the bank's board-approved customer protection policy.

Page 2
3. Disputes about merchant transactions
For disputes with a merchant - for example goods or services not received, a duplicate charge, or an incorrect amount - you must raise the dispute within 90 days of the transaction date. Disputes raised after 90 days cannot be taken up with the card network.

4. How to raise a dispute
Raise the dispute in the mobile app (Cards > Transactions > Dispute), through phone banking, or by submitting the card dispute form at any branch. Attach the statement extract and any merchant correspondence. For fraud above INR 50,000, a copy of the police complaint or cyber-crime report is also required.

5. What happens next
- You receive an acknowledgement with a dispute reference number within 24 hours.
- For unauthorised transactions, a temporary (shadow) credit is given within 10 working days.
- The bank resolves the dispute within 90 days. If it is not resolved, the temporary credit becomes permanent.
- If you are not satisfied with the outcome, you may escalate to the bank's Principal Nodal Officer and then to the banking ombudsman.
"""

PRIVACY = """NIMBUS RETAIL BANK - CUSTOMER PRIVACY POLICY
Version 3.0, effective 1 April 2026

Page 1
1. Information we collect
We collect identity and KYC information (name, date of birth, address, PAN, Aadhaar number), contact details, account and transaction data, device and log information from our digital channels, and information from credit bureaus when you apply for credit.

2. Why we use it
We use personal data only to open and operate accounts, process transactions, meet legal and regulatory obligations (including KYC and anti-money-laundering rules), prevent fraud, assess credit applications, and provide customer service. Marketing messages are sent only with your consent, which you can withdraw at any time in the app.

3. Who we share it with
We share data only with regulators and law-enforcement agencies when required by law, credit information companies, payment networks and service providers who process data on our behalf under contract. Nimbus Retail Bank does not sell customer data.

Page 2
4. How long we keep it
KYC records and transaction records are kept for 8 years after the account is closed or the business relationship ends, as required by anti-money-laundering regulations. Call recordings are kept for 2 years. Marketing preferences are deleted within 30 days of a withdrawal of consent.

5. Your rights
You may ask to access the personal data we hold about you, to correct inaccurate data, and to withdraw consent for optional processing. Deletion requests are honoured except where the law requires us to keep the record.

6. Contact and grievances
Write to the Data Protection Officer through the "Privacy request" form in the mobile app or at any branch. We respond within 30 days.

7. Security
Data is encrypted in transit and at rest. Staff access customer data only on a need-to-know basis and all access is logged.
"""

FD = """NIMBUS RETAIL BANK - FIXED DEPOSIT RATES AND RULES
Circular FD-2026-11, effective 15 November 2026

Page 1
1. Interest rates for resident individuals (deposits below INR 3 crore)
- 7 to 45 days: 3.50% per annum
- 46 to 179 days: 5.25% per annum
- 180 days to less than 1 year: 6.25% per annum
- 1 year to less than 2 years: 7.10% per annum
- 2 years to 5 years: 7.00% per annum
- 5-year tax-saver fixed deposit: 6.90% per annum
Senior citizens (aged 60 and above) receive an additional 0.50% per annum on all tenures.

2. Minimum deposit
The minimum fixed deposit is INR 5,000. Tax-saver deposits are accepted up to INR 1,50,000 per financial year.

Page 2
3. Premature withdrawal
Fixed deposits may be withdrawn before maturity. The interest paid is the rate applicable to the period the deposit actually remained with the bank, minus a premature withdrawal penalty of 1% per annum. No interest is paid on deposits withdrawn within 7 days. The 5-year tax-saver fixed deposit cannot be withdrawn before maturity.

4. Auto-renewal
Unless the customer instructs otherwise, a maturing deposit is renewed automatically for the same tenure at the rate in force on the maturity date.
"""


def pdf(path, title, pages):
    doc = FPDF()
    doc.set_margins(18, 18, 18)
    doc.set_auto_page_break(False)
    for i, body in enumerate(pages, 1):
        doc.add_page()
        doc.set_font("Helvetica", "B", 13)
        doc.multi_cell(0, 7, title)
        doc.ln(3)
        doc.set_font("Helvetica", "", 10.5)
        for para in body.split("\n"):
            doc.multi_cell(0, 5.6, para)
            doc.ln(1.5)
        doc.set_y(-15)
        doc.set_font("Helvetica", "I", 8)
        doc.cell(0, 8, f"Page {i} of {len(pages)} - Nimbus Retail Bank - fictional document for training use", align="C")
    doc.output(path)


def docx(path, pages):
    d = Document()
    for i, (heading, lines) in enumerate(pages):
        if i:
            d.add_page_break()
        d.add_heading(heading, level=1 if i == 0 else 2)
        for line in lines:
            if line[:2].rstrip(".").isdigit():
                d.add_heading(line, level=3)
            else:
                d.add_paragraph(line, style="List Bullet" if not line.startswith(("Personal", "Eligibility", "Self")) else None)
    d.save(path)


if __name__ == "__main__":
    os.makedirs(os.path.join(ROOT, "demo"), exist_ok=True)
    for stale in ("card-dispute-procedure.txt", "fees-and-charges.txt", "loan-eligibility.txt", "privacy-policy.txt",
                  "savings-account-terms.txt"):
        p = os.path.join(ROOT, stale)
        if os.path.exists(p):
            os.remove(p)
    pdf(os.path.join(ROOT, "savings-account-terms.pdf"), *SAVINGS)
    pdf(os.path.join(ROOT, "fees-and-charges-schedule.pdf"), *FEES)
    docx(os.path.join(ROOT, "personal-loan-eligibility-policy.docx"), LOAN_PAGES)
    with open(os.path.join(ROOT, "card-dispute-procedure.txt"), "w", encoding="utf-8") as f:
        f.write(DISPUTE)
    with open(os.path.join(ROOT, "privacy-policy.txt"), "w", encoding="utf-8") as f:
        f.write(PRIVACY)
    with open(os.path.join(ROOT, "demo", "fixed-deposit-rates.txt"), "w", encoding="utf-8") as f:
        f.write(FD)
    print("sample documents written to", os.path.abspath(ROOT))
