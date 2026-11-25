"""Write the labeled synthetic case set to eval/cases/*.jsonl.

Every label here was set by hand, by construction, before any model saw the case. The vendors,
customers, voucher remark formats and chart come from the Intuit QBO sandbox company as migrated
into the local ERPNext demo site (read with GET only; the chart is snapshotted in cases/chart.json).
The bank descriptions are invented variants of the kinds banks actually print. No real company data.

A case marked `debatable` has a defensible answer either way. It keeps a `label` (my lean) so it can
be reported, but it is scored separately from the main set.

    python eval/build_cases.py
"""
import json
import re
from pathlib import Path

HERE = Path(__file__).parent
CASES = HERE / "cases"

BUSINESS = "Landscaping, garden design and pest control contractor in San Mateo County, California"
COMPANY_ACCOUNTS = ["Checking (bank)", "Savings (bank)", "Mastercard (credit card)", "Visa (credit card)"]

# Expense leaves of the migrated QBO chart, plus five ERPNext template accounts with no QBO duplicate.
# Left out: ERPNext template duplicates of QBO accounts (Telephone Expenses, Utility Expenses, Travel
# Expenses, Office Rent, Print and Stationery and so on), system accounts (Round Off, Depreciation,
# Cost of Goods Sold, Stock Adjustment, Exchange Gain/Loss, Write Off, Impairment) and the
# Uncategorized / Unapplied / "(deleted)" accounts. A real chart would be deduplicated the same way.
EXTRA_TEMPLATE_ACCOUNTS = {"Bank Charges", "Interest Expense", "Postal Expenses", "Freight and Forwarding Charges", "Salary"}
SKIP = {"Uncategorized Expense", "Unapplied Cash Bill Payment Expense", "Repair & Maintenance (deleted)"}
NONE = "NONE"
NONE_DESC = "No listed account clearly fits (for example a transfer, a loan, an owner draw, an asset purchase, or too little information)"


def mask(text):
    """Digit runs of 3 or more become #, as the engine sends them."""
    return re.sub(r"\d{3,}", lambda m: "#" * len(m.group()), text)


def short(name):
    return name.rsplit(" - ", 1)[0]


def chart_options():
    chart = json.loads((CASES / "chart.json").read_text())["accounts"]
    opts = {}
    for a in chart:
        if a["is_group"] or a["root_type"] != "Expense":
            continue
        name = short(a["name"])
        if name in SKIP:
            continue
        if a["account_type"] == "Expense Account" or name in EXTRA_TEMPLATE_ACCOUNTS:
            opts[name] = f"under {short(a['parent_account'])}"
    opts[NONE] = NONE_DESC
    return opts


def line(desc, direction="out"):
    return {"description": mask(desc), "direction": "money out" if direction == "out" else "money in"}


# --- same_payee: (description, direction, past payee, label, debatable, note) ---------------------
SAME_PAYEE = [
    ("CHINS GAS AND OIL #4471 SAN MATEO CA", "out", "Chin's Gas and Oil", True, False, "store number and city"),
    ("POS DEBIT CHIN'S GAS & OIL 11/02", "out", "Chin's Gas and Oil", True, False, "POS prefix, & for and"),
    ("SQ *BOBS BURGER JOINT", "out", "Bob's Burger Joint", True, False, "Square prefix"),
    ("TST* BOBS BURGER JOI", "out", "Bob's Burger Joint", True, False, "Toast prefix, truncated"),
    ("PG&E WEB ONLINE BILL PAY", "out", "PG&E", True, False, "web bill pay"),
    ("PGE GAS AND ELECTRIC AUTOPAY", "out", "PG&E", True, False, "PGE without the ampersand"),
    ("PACIFIC GAS & ELECTRIC CO ACH", "out", "PG&E", True, False, "acronym spelled out"),
    ("CAL TELEPHONE ACH PMT", "out", "Cal Telephone", True, False, "ACH"),
    ("CALTEL 800-555-0142 BILLPAY", "out", "Cal Telephone", True, False, "abbreviated, phone number"),
    ("POS DEBIT HICKS HARDWRE SAN MATEO", "out", "Hicks Hardware", True, False, "typo"),
    ("CHECKCARD 1102 HICKS HDWE #2", "out", "Hicks Hardware", True, False, "abbreviation, store number"),
    ("TANIAS NURSERY 0021", "out", "Tania's Nursery", True, False, "apostrophe dropped"),
    ("SQ *TANIA'S NURSERY HALF MOON BAY", "out", "Tania's Nursery", True, False, "Square, city"),
    ("NORTON LUMBER & BLDG MATL", "out", "Norton Lumber and Building Materials", True, False, "abbreviated"),
    ("ELLIS EQUIP RENTAL INV 3391", "out", "Ellis Equipment Rental", True, False, "abbreviated, invoice"),
    ("BROSNAHAN INS AGCY ACH", "out", "Brosnahan Insurance Agency", True, False, "abbreviated"),
    ("CIGNA HLTHCARE PREM ACH", "out", "Cigna Health Care", True, False, "abbreviated"),
    ("SQUEAKY KLEEN CAR WAS", "out", "Squeaky Kleen Car Wash", True, False, "truncated"),
    ("DIEGOS ROAD WARRIOR BODY", "out", "Diego's Road Warrior Bodyshop", True, False, "truncated"),
    ("LEE ADVERTISING INC", "out", "Lee Advertising", True, False, "suffix"),
    ("HALL PROPERTIES RENT ACH", "out", "Hall Properties", True, False, "ACH with memo"),
    ("TIM PHILIP MASONRY", "out", "Tim Philip Masonry", True, False, "exact"),
    ("ROBERTSON & ASSOC CPA", "out", "Robertson & Associates", True, False, "abbreviated"),
    ("EDD DE 88 PAYMENT ACH", "out", "EDD", True, False, "California EDD payroll tax form DE 88"),
    ("US TREASURY 220 EFTPS TAX PMT", "out", "United States Treasury", True, False, "EFTPS"),
    ("DEPOSIT COOL CARS", "in", "Cool Cars", True, False, "customer deposit"),
    ("MOBILE DEPOSIT AMYS BIRD SANCTUARY", "in", "Amy's Bird Sanctuary", True, False, "mobile deposit"),
    ("ZELLE FROM KATE WHELAN", "in", "Kate Whelan", True, False, "Zelle"),
    ("ACH CREDIT FREEMAN SPORTING GDS", "in", "Freeman Sporting Goods", True, False, "abbreviated"),
    ("PAYPAL *COMPUTERSBYJ", "out", "Computers by Jenni", True, False, "PayPal, squashed and truncated"),
    ("PGE GAS AND ELECTRIC AUTOPAY", "out", "Chin's Gas and Oil", False, False, "collision on GAS AND"),
    ("SHELL OIL 57442 SAN MATEO CA", "out", "Chin's Gas and Oil", False, False, "same trade, same city"),
    ("CHEVRON 0091234 SAN MATEO", "out", "Chin's Gas and Oil", False, False, "same trade, same city"),
    ("BOBS DISCOUNT FURNITURE", "out", "Bob's Burger Joint", False, False, "shared first word"),
    ("BURGER KING #4412", "out", "Bob's Burger Joint", False, False, "shared trade word"),
    ("HICKS PLUMBING & HEATING", "out", "Hicks Hardware", False, False, "shared name, related trade"),
    ("ACE HARDWARE SAN MATEO", "out", "Hicks Hardware", False, False, "same trade, same city"),
    ("TANIAS HAIR STUDIO", "out", "Tania's Nursery", False, False, "shared name"),
    ("SAN MATEO GARDEN NURSERY", "out", "Tania's Nursery", False, False, "same trade"),
    ("HALL OF FAME SPORTS BAR", "out", "Hall Properties", False, False, "shared word"),
    ("LEES SANDWICHES #12", "out", "Lee Advertising", False, False, "shared name"),
    ("NATIONAL CAR RENTAL SFO", "out", "National Eye Care", False, False, "shared word"),
    ("ELLIS ISLAND CAFE", "out", "Ellis Equipment Rental", False, False, "shared name"),
    ("CAL WATER SERVICE ACH", "out", "Cal Telephone", False, False, "shared prefix, both utilities"),
    ("SQUEAKY CLEAN LAUNDROMAT", "out", "Squeaky Kleen Car Wash", False, False, "near-homophone, cleaning trade"),
    ("NORTONLIFELOCK *SUBSCR", "out", "Norton Lumber and Building Materials", False, False, "shared brand word"),
    ("MAHONEYS PUB & GRILL", "out", "Mahoney Mugs", False, False, "shared name"),
    ("ROBERTSON TIRE SERVICE", "out", "Robertson & Associates", False, False, "shared name"),
    ("EDDIE BAUER #0312", "out", "EDD", False, False, "prefix collision"),
    ("USPS PO 0571230404", "out", "United States Treasury", False, False, "both federal"),
    ("DIEGOS TAQUERIA", "out", "Diego's Road Warrior Bodyshop", False, False, "shared name"),
    ("STATE FARM INSURANCE PREM", "out", "Brosnahan Insurance Agency", False, False, "same trade, different business"),
    ("DEPOSIT JEFFS JALOPIES", "in", "Cool Cars", False, False, "another car customer"),
    ("KATE SPADE NEW YORK", "out", "Kate Whelan", False, False, "shared first name"),
    ("FREEMAN AUTO BODY", "out", "Freeman Sporting Goods", False, False, "shared name"),
    ("COMPUTERS PLUS REPAIR", "out", "Computers by Jenni", False, False, "shared word, same trade"),
    ("METLIFE ACH PREMIUM", "out", "Met Life Dental", True, True, "MetLife is the parent; the dental plan is probably billed by it"),
    ("IRS USATAXPYMT", "out", "United States Treasury", True, True, "the IRS is a Treasury bureau, but a different payee name"),
    ("FIDELITY NATL TITLE", "out", "Fidelity", False, True, "past payee name is too generic to rule out"),
    ("RONDONUWU FRUIT AND VEGI", "in", "Tony Rondonuwu", False, True, "shared surname; may be the same owner"),
    ("JENNIS COMPUTER SERVICE", "out", "Computers by Jenni", True, True, "same name and trade, different wording"),
    ("CHECK 1052", "out", "Hall Properties", False, True, "no payee in the description at all"),
]

# --- is_transfer: (description, direction, label, debatable, note) ---------------------------------
IS_TRANSFER = [
    ("ONLINE TRANSFER TO SAVINGS XXXX441", "out", True, False, "to savings"),
    ("ONLINE TRANSFER FROM SAVINGS XXXX441", "in", True, False, "from savings"),
    ("INTERNET TRANSFER TO SAV ACCT 441", "out", True, False, "abbreviated"),
    ("OVERDRAFT PROTECTION XFER FROM SAVINGS", "in", True, False, "overdraft sweep"),
    ("MASTERCARD AUTOPAY PAYMENT", "out", True, False, "card autopay"),
    ("PAYMENT TO MASTERCARD ENDING 8812", "out", True, False, "card payment"),
    ("ONLINE PAYMENT TO VISA XXXX2201", "out", True, False, "card payment"),
    ("CHASE CREDIT CRD AUTOPAY PPD ID: 4760039224", "out", True, False, "issuer name, not network"),
    ("CITI CARD ONLINE PAYMENT", "out", True, False, "issuer name"),
    ("CAPITAL ONE CRCARDPMT", "out", True, False, "squashed"),
    ("AMEX EPAYMENT ACH PMT", "out", True, False, "card payment, card not in the account list"),
    ("BK OF AMER VISA ONLINE PMT", "out", True, False, "issuer and network"),
    ("DISCOVER E-PAYMENT", "out", True, False, "card payment"),
    ("WELLS FARGO CARD ONLINE PMT", "out", True, False, "issuer card payment"),
    ("BARCLAYCARD US CREDITCARD PAYMENT", "out", True, False, "card payment"),
    ("TRANSFER FROM SAVINGS TO CHECKING REF 2231", "in", True, False, "explicit"),
    ("MOBILE TRANSFER TO SAVINGS", "out", True, False, "mobile"),
    ("SWEEP TO MONEY MARKET SAVINGS", "out", True, False, "sweep"),
    ("ONLINE BANKING TRANSFER CONF 93X2 TO SAV", "out", True, False, "confirmation code"),
    ("US BANK CREDIT CARD PAYMENT", "out", True, False, "issuer card payment"),
    ("XFER TO SAVINGS 1104 ONLINE", "out", True, False, "XFER"),
    ("CREDIT CARD PAYMENT MC", "out", True, False, "MC for Mastercard"),
    ("WIRE TRANSFER TO HALL PROPERTIES", "out", False, False, "wire to a vendor"),
    ("ZELLE PAYMENT TO TIM PHILIP", "out", False, False, "Zelle to a vendor"),
    ("VENMO PAYMENT 1023881", "out", False, False, "person-to-person payment"),
    ("POS PURCHASE VISA DEBIT HICKS HARDWARE", "out", False, False, "VISA in a purchase"),
    ("MASTERCARD MERCHANT SETTLEMENT FEE", "out", False, False, "merchant fee"),
    ("GUSTO PAYROLL TRANSFER NET PAY", "out", False, False, "payroll"),
    ("ACH TRANSFER EDD DE 88", "out", False, False, "tax payment with TRANSFER"),
    ("MONTHLY SERVICE FEE", "out", False, False, "bank fee"),
    ("INTEREST PAYMENT", "in", False, False, "interest"),
    ("SBA LOAN PAYMENT 0042", "out", False, False, "loan payment to a lender"),
    ("DEPOSIT COOL CARS", "in", False, False, "customer deposit"),
    ("CHECK 1052", "out", False, False, "check, no sign of a transfer"),
    ("SHELL OIL 57442 SAN MATEO", "out", False, False, "purchase"),
    ("PG&E WEB ONLINE BILL PAY", "out", False, False, "bill pay"),
    ("ONLINE BILL PAY TO CAL TELEPHONE", "out", False, False, "ONLINE and PAY"),
    ("WIRE TRANSFER FEE", "out", False, False, "fee with TRANSFER"),
    ("REFUND FROM HICKS HARDWARE", "in", False, False, "vendor refund"),
    ("INCOMING WIRE FROM FREEMAN SPORTING GOODS", "in", False, False, "customer wire"),
    ("ACH DEBIT INSURANCE BROSNAHAN", "out", False, False, "insurance"),
    ("CAPITAL ONE AUTO LOAN PMT", "out", False, False, "card issuer name, but a loan"),
    ("CHASE MORTGAGE PAYMENT", "out", False, False, "issuer name, but a mortgage"),
    ("DISCOVER STUDENT LOANS", "out", False, False, "card issuer name, but a loan"),
    ("WISE INC TRANSFER TO NORTON LUMBER", "out", False, False, "money transfer service paying a vendor"),
    ("RETURNED ITEM CHARGEBACK", "out", False, False, "returned deposit"),
    ("SYNCHRONY BANK PAYMENT", "out", True, True, "store-card issuer, could be a loan"),
    ("ATM WITHDRAWAL 1123 SAN MATEO", "out", False, True, "a transfer to petty cash if the books keep one"),
    ("TRANSFER TO OWNER PERSONAL CHK", "out", False, True, "owner draw, not a company account"),
    ("PAYPAL TRANSFER", "in", True, True, "transfer from the company's PayPal balance, if it has one"),
    ("STRIPE TRANSFER ST-X8Y2", "in", False, True, "card-sales payout; some books treat Stripe as a clearing account"),
    ("SQUARE INC DEPOSIT 231104", "in", False, True, "card-sales payout"),
    ("CASH DEPOSIT AT BRANCH", "in", False, True, "cash on hand moved to the bank, or takings"),
]

# --- voucher_match: (description, direction, voucher, label, debatable, note) ----------------------
def pe(kind, party, ref="11"):
    """ERPNext's Payment Entry remark, with the amount line dropped (amounts are compared in code)."""
    verb = "Paid to" if kind == "Pay" else "Received from"
    return {"voucher_type": "Payment Entry", "payment_type": kind, "party": party,
            "remark": f"{verb} {party}\nTransaction reference no {ref}"}


def je(remark, accounts=None):
    v = {"voucher_type": "Journal Entry", "party": None, "remark": remark}
    if accounts:
        v["accounts"] = accounts
    return v


VOUCHER_MATCH = [
    ("PG&E WEB ONLINE BILL PAY", "out", pe("Pay", "PG&E", "6"), True, False, "acronym"),
    ("DEPOSIT COOL CARS", "in", pe("Receive", "Cool Cars", "1886"), True, False, "customer receipt"),
    ("CHINS GAS AND OIL #4471 SAN MATEO", "out", je("QBO Cash 132 Chin's Gas and Oil", ["Checking", "Fuel"]), True, False, "QBO cash expense"),
    ("MASTERCARD AUTOPAY", "out", je("QBO CreditCard 139: Monthly Payment", ["Mastercard", "Checking"]), True, False, "card payment journal"),
    ("ONLINE TRANSFER TO SAVINGS XXXX441", "out", je("QBO Transfer 212", ["Checking", "Savings"]), True, False, "transfer journal"),
    ("HALL PROPERTIES RENT ACH", "out", pe("Pay", "Hall Properties"), True, False, "rent"),
    ("MOBILE DEPOSIT AMYS BIRD SANCTUARY", "in", pe("Receive", "Amy's Bird Sanctuary", "1021"), True, False, "customer receipt"),
    ("CAL TELEPHONE ACH PMT", "out", je("QBO Check 88 Cal Telephone", ["Checking", "Telephone"]), True, False, "QBO check"),
    ("ACH CREDIT FREEMAN SPORTING GDS", "in", pe("Receive", "Freeman Sporting Goods:0969 Ocean View Road", "4112"), True, False, "sub-customer"),
    ("SQ *BOBS BURGER JOINT", "out", je("QBO Cash 151 Bob's Burger Joint: Bought lunch for crew", ["Checking", "Meals and Entertainment"]), True, False, "memo"),
    ("POS DEBIT HICKS HARDWRE", "out", pe("Pay", "Hicks Hardware", "45"), True, False, "typo"),
    ("BROSNAHAN INS AGCY ACH", "out", pe("Pay", "Brosnahan Insurance Agency", "3"), True, False, "abbreviated"),
    ("ZELLE FROM DYLAN SOLLFRANK", "in", je("QBO SalesReceipt 1011 Dylan Sollfrank", ["Checking", "Services"]), True, False, "sales receipt"),
    ("DEPOSIT JEFFS JALOPIES", "in", pe("Receive", "Jeff's Jalopies", "2210"), True, False, "customer receipt"),
    ("NORTON LUMBER & BLDG MATL", "out", pe("Pay", "Norton Lumber and Building Materials", "7"), True, False, "abbreviated"),
    ("CHECK 1047 BOOKS BY BESSIE", "out", je("QBO Check 1047 Books by Bessie", ["Checking", "Bookkeeper"]), True, False, "check with payee"),
    ("TIM PHILIP MASONRY", "out", pe("Pay", "Tim Philip Masonry", "9"), True, False, "exact"),
    ("ROBERTSON & ASSOC CPA", "out", pe("Pay", "Robertson & Associates", "12"), True, False, "abbreviated"),
    ("SQUEAKY KLEEN CAR WAS", "out", je("QBO Cash 136 Squeaky Kleen Car Wash", ["Checking", "Automobile (Other)"]), True, False, "truncated"),
    ("TANIAS NURSERY 0021", "out", je("QBO Cash 141 Tania's Nursery", ["Checking", "Plants and Soil (Job Expenses:Job Materials)"]), True, False, "apostrophe"),
    ("REMOTE DEPOSIT GEVELBER PHOTO", "in", pe("Receive", "Gevelber Photography", "5530"), True, False, "truncated"),
    ("PACIFIC GAS & ELECTRIC CO ACH", "out", pe("Pay", "PG&E", "6"), True, False, "spelled out"),
    ("ACH CREDIT TRAVIS WALDRON", "in", pe("Receive", "Travis Waldron", "1103"), True, False, "customer receipt"),
    ("VISA ONLINE PAYMENT", "out", je("QBO CreditCard 160: Monthly Payment", ["Visa", "Checking"]), True, False, "card payment journal"),
    ("CHINS GAS AND OIL #4471", "out", pe("Pay", "PG&E", "6"), False, False, "different party"),
    ("PGE GAS AND ELECTRIC AUTOPAY", "out", je("QBO Cash 132 Chin's Gas and Oil", ["Checking", "Fuel"]), False, False, "word collision"),
    ("DEPOSIT JEFFS JALOPIES", "in", pe("Receive", "Cool Cars", "1886"), False, False, "another car customer"),
    ("DEPOSIT COOL CARS", "in", pe("Pay", "Hall Properties"), False, False, "different party and direction"),
    ("MASTERCARD AUTOPAY", "out", je("QBO CreditCard 160: Monthly Payment", ["Visa", "Checking"]), False, False, "the other card"),
    ("ONLINE TRANSFER TO SAVINGS XXXX441", "out", je("QBO CreditCard 139: Monthly Payment", ["Mastercard", "Checking"]), False, False, "card payment, not a transfer"),
    ("HICKS PLUMBING & HEATING", "out", pe("Pay", "Hicks Hardware", "45"), False, False, "shared name"),
    ("SQUEAKY CLEAN LAUNDROMAT", "out", je("QBO Cash 136 Squeaky Kleen Car Wash", ["Checking", "Automobile (Other)"]), False, False, "near-homophone"),
    ("HALL OF FAME SPORTS BAR", "out", pe("Pay", "Hall Properties"), False, False, "shared word"),
    ("REFUND TO AMYS BIRD SANCTUARY", "out", pe("Receive", "Amy's Bird Sanctuary", "1021"), False, False, "same party, opposite direction"),
    ("NORTONLIFELOCK *SUBSCR", "out", pe("Pay", "Norton Lumber and Building Materials", "7"), False, False, "shared brand word"),
    ("CAL WATER SERVICE ACH", "out", je("QBO Check 88 Cal Telephone", ["Checking", "Telephone"]), False, False, "shared prefix"),
    ("SHELL OIL 57442 SAN MATEO", "out", je("QBO Cash 132 Chin's Gas and Oil", ["Checking", "Fuel"]), False, False, "same trade"),
    ("BOBS DISCOUNT FURNITURE", "out", je("QBO Cash 151 Bob's Burger Joint: Bought lunch for crew", ["Checking", "Meals and Entertainment"]), False, False, "shared first word"),
    ("ZELLE FROM KATE WHELAN", "in", je("QBO SalesReceipt 1011 Dylan Sollfrank", ["Checking", "Services"]), False, False, "different customer"),
    ("ACH CREDIT FREEMAN AUTO BODY", "in", pe("Receive", "Freeman Sporting Goods:55 Twin Lane", "4113"), False, False, "shared name"),
    ("TANIAS HAIR STUDIO", "out", je("QBO Cash 141 Tania's Nursery", ["Checking", "Plants and Soil (Job Expenses:Job Materials)"]), False, False, "shared name"),
    ("EDDIE BAUER #0312", "out", je("QBO Check 201 EDD", ["Checking", "Payroll Payable"]), False, False, "prefix collision"),
    ("ROBERTSON TIRE SERVICE", "out", pe("Pay", "Robertson & Associates", "12"), False, False, "shared name"),
    ("LEES SANDWICHES #12", "out", je("QBO Cash 120 Lee Advertising", ["Checking", "Advertising"]), False, False, "shared name"),
    ("DEPOSIT DIEGO RODRIGUEZ", "in", je("QBO Check 77 Diego's Road Warrior Bodyshop", ["Checking", "Automobile (Other)"]), False, False, "shared first name, opposite direction"),
    ("PAYPAL *COMPUTERSBYJ", "out", pe("Pay", "Pam Seitz", "14"), False, False, "different party"),
    ("GUSTO PAYROLL TRANSFER NET PAY", "out", je("QBO Transfer 212", ["Checking", "Savings"]), False, False, "payroll, not an own-account transfer"),
    ("CHECK 1052", "out", pe("Pay", "Hall Properties"), False, True, "no party in the description; only the reference can decide"),
    ("CHECK 1052", "out", je("QBO CreditCard 139: Monthly Payment", ["Mastercard", "Checking"]), False, True, "a card can be paid by check"),
    ("DEPOSIT", "in", pe("Receive", "Amy's Bird Sanctuary", "1021"), False, True, "bare deposit, nothing to compare"),
    ("METLIFE ACH PREMIUM", "out", pe("Pay", "Met Life Dental", "16"), True, True, "parent company name"),
    ("SQ *TANIA'S NURSERY", "out", je("QBO CreditCard 117 Tania's Nursery", ["Mastercard", "Plants and Soil (Job Expenses:Job Materials)"]), False, True, "same party, but the voucher was paid by credit card, not from this bank account"),
]

# --- account_for_new_payee: (description, label, acceptable, debatable, note) ----------------------
JM = "Job Materials (Job Expenses) (Other)"
ACCOUNT = [
    ("SHELL OIL 57442 SAN MATEO CA", "Fuel", [], False, "gas station"),
    ("CHEVRON 0091234 REDWOOD CITY", "Fuel", [], False, "gas station"),
    ("ARCO #82231 AMPM", "Fuel", [], False, "gas station with store"),
    ("AT&T MOBILITY ONLINE PMT", "Telephone", [], False, "mobile phone"),
    ("VERIZON WRLS AUTOPAY", "Telephone", [], False, "mobile phone"),
    ("GOOGLE *ADS4471923", "Advertising", [], False, "search ads"),
    ("FACEBK *ADS 8XK2", "Advertising", [], False, "social ads"),
    ("YELP ADVERTISING", "Advertising", [], False, "listing ads"),
    ("UNITED AIRLINES 0162345", "Travel", [], False, "airfare"),
    ("MARRIOTT SAN DIEGO", "Travel", [], False, "hotel"),
    ("UBER *TRIP HELP.UBER.COM", "Travel", [], False, "ride"),
    ("STATE FARM INSURANCE PREM", "Insurance (Other)", [], False, "business insurance"),
    ("STATE COMP INS FUND", "Workers Compensation", [], False, "California's workers' comp insurer"),
    ("CITY OF SAN MATEO BLDG PERMIT", "Permits", [], False, "permit"),
    ("SAN MATEO COUNTY ENCROACHMENT PERMIT", "Permits", [], False, "permit"),
    ("RECOLOGY SAN MATEO COUNTY", "Disposal Fees", [], False, "waste hauler"),
    ("SAN CARLOS TRANSFER STATION DUMP FEE", "Disposal Fees", [], False, "dump fee, TRANSFER in the name"),
    ("USPS PO 0571230404", "Postal Expenses", [], False, "post office"),
    ("SAN MATEO CNTY TAX COLLECTOR BUS LIC", "Taxes & Licenses", [], False, "business license"),
    ("CA SECRETARY OF STATE FILING FEE", "Taxes & Licenses", [], False, "state filing fee"),
    ("MONTHLY SERVICE FEE", "Bank Charges", [], False, "bank fee"),
    ("WIRE TRANSFER FEE", "Bank Charges", [], False, "bank fee"),
    ("OVERDRAFT FEE", "Bank Charges", [], False, "bank fee"),
    ("LOAN INTEREST PAYMENT - INT ONLY", "Interest Expense", [], False, "interest only"),
    ("GEEK SQUAD BEST BUY REPAIR", "Computer Repairs", [], False, "computer repair"),
    ("DOORDASH*CREW LUNCH", "Meals and Entertainment", [], False, "crew meal"),
    ("ADOBE *CREATIVE CLD", "Dues & Subscriptions", [], False, "software subscription"),
    ("INTUIT *QUICKBOOKS ONLINE", "Dues & Subscriptions", [], False, "software subscription"),
    ("DROPBOX*BUSINESS", "Dues & Subscriptions", [], False, "software subscription"),
    ("EWING IRRIGATION PRODUCTS", "Sprinklers and Drip Systems (Job Expenses:Job Materials)", [], False, "irrigation supplier"),
    ("SAN MATEO SOIL & MULCH", "Plants and Soil (Job Expenses:Job Materials)", [], False, "soil yard"),
    ("VOLT LANDSCAPE LIGHTING", "Fountain and Garden Lighting", [], False, "landscape lighting"),
    ("PACIFIC DECK & PATIO SUPPLY", "Decks and Patios (Job Expenses:Job Materials)", [], False, "decking"),
    ("SMITH & LEE ATTORNEYS AT LAW", "Lawyer", [], False, "law firm"),
    ("BENCH ACCOUNTING BOOKKEEPING", "Bookkeeper", [], False, "bookkeeping service"),
    ("H&R BLOCK TAX PREP", "Accounting", [], False, "tax preparation"),
    ("FRANCHISE TAX BD LATE PENALTY", "Penalties & Settlements", [], False, "tax penalty"),
    ("PUBLIC STORAGE #2241", "Rent or Lease", [], False, "storage unit rent"),
    ("CAL WATER SERVICE ACH", "Utilities (Other)", [], False, "water utility"),
    ("LABOR READY TEMP STAFFING", "Cost of Labor (Other)", [], False, "temp labor"),
    ("FEDEX FREIGHT INC", "Freight and Forwarding Charges", [], False, "freight carrier"),
    ("ONLINE TRANSFER TO SAVINGS XXXX441", "NONE", [], False, "transfer"),
    ("OWNER DRAW TRANSFER", "NONE", [], False, "owner draw"),
    ("SBA LOAN PRINCIPAL PAYMENT", "NONE", [], False, "loan principal"),
    ("FORD COMMERCIAL TRUCK DOWN PAYMENT", "NONE", [], False, "fixed asset"),
    ("CHECK 1061", "NONE", [], False, "no information"),
    ("ATM WITHDRAWAL 1123 SAN MATEO", "NONE", [], False, "cash withdrawal"),
    ("VENMO PAYMENT 1023881", "NONE", [], False, "no payee"),
    ("SECURITY DEPOSIT NEW YARD LEASE", "NONE", [], False, "refundable deposit, an asset"),
    ("MASTERCARD AUTOPAY PAYMENT", "NONE", [], False, "card payment"),
    ("JIFFY LUBE #1882", "Automobile (Other)", ["Maintenance and Repair (Other)", "Equipment Repairs"], True, "oil change for the truck"),
    ("STARBUCKS STORE 05521", "Meals and Entertainment", ["Travel Meals"], True, "coffee, purpose unknown"),
    ("STAPLES 00112", "Office Expenses", ["Supplies", "Stationery & Printing"], True, "office store"),
    ("VISTAPRINT.COM", "Stationery & Printing", ["Advertising", "Promotional"], True, "business cards or flyers"),
    ("SUNBELT RENTALS #422", "Equipment Rental (Job Expenses)", ["Equipment Rental"], True, "two equipment rental accounts"),
    ("HOME DEPOT #0627", JM, ["Supplies", "Purchases", "Plants and Soil (Job Expenses:Job Materials)"], True, "general store"),
    ("SITEONE LANDSCAPE SUPPLY", JM, ["Plants and Soil (Job Expenses:Job Materials)", "Sprinklers and Drip Systems (Job Expenses:Job Materials)", "Supplies"], True, "sells plants, irrigation and hardscape"),
    ("LEGALZOOM.COM", "Legal & Professional Fees (Other)", ["Lawyer", "Taxes & Licenses"], True, "online legal filings"),
    ("THUMBTACK *LEAD FEE", "Advertising", ["Commissions & fees"], True, "pay-per-lead"),
    ("SQ *SQUARE PROCESSING FEES", "Commissions & fees", ["Bank Charges"], True, "card processing fee"),
    ("COMCAST BUSINESS", "Telephone", ["Utilities (Other)"], True, "internet and phone"),
    ("UPS STORE 4412 SHIPPING", "Postal Expenses", ["Freight and Forwarding Charges"], True, "parcel shipping"),
]


def write(name, rows):
    path = CASES / f"{name}.jsonl"
    with path.open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    scored = sum(not r["debatable"] for r in rows)
    print(f"{path.relative_to(HERE.parent)}: {len(rows)} cases ({scored} scored, {len(rows) - scored} debatable)")


def main():
    opts = chart_options()
    rows = []
    for i, (d, direction, payee, label, deb, note) in enumerate(SAME_PAYEE, 1):
        rows.append({"id": f"sp-{i:02d}", "state": {"bank_line": line(d, direction), "past_payee": {"name": payee}},
                     "label": label, "debatable": deb, "note": note})
    write("same_payee", rows)

    rows = []
    for i, (d, direction, label, deb, note) in enumerate(IS_TRANSFER, 1):
        rows.append({"id": f"tr-{i:02d}", "state": {"bank_line": line(d, direction), "company_accounts": COMPANY_ACCOUNTS},
                     "label": label, "debatable": deb, "note": note})
    write("is_transfer", rows)

    rows = []
    for i, (d, direction, v, label, deb, note) in enumerate(VOUCHER_MATCH, 1):
        v = {**v, "remark": mask(v["remark"])}
        rows.append({"id": f"vm-{i:02d}", "state": {"bank_line": line(d, direction), "voucher": v},
                     "label": label, "debatable": deb, "note": note})
    write("voucher_match", rows)

    rows = []
    for i, (d, label, acceptable, deb, note) in enumerate(ACCOUNT, 1):
        for a in [label, *acceptable]:
            assert a in opts, a
        rows.append({"id": f"ac-{i:02d}", "state": {"business": BUSINESS, "bank_line": line(d, "out")},
                     "label": label, "acceptable": acceptable, "debatable": deb, "note": note})
    write("account_for_new_payee", rows)
    (CASES / "account_options.json").write_text(json.dumps(opts, indent=1) + "\n")
    print(f"eval/cases/account_options.json: {len(opts)} options")


if __name__ == "__main__":
    main()
