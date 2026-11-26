"""The synthetic business behind the benchmark: who it pays, who pays it, and how often.

Everything here is invented for the benchmark, layered on the Intuit sandbox company (a
landscaping business, "Sandbox Company US 391f"). Merchant names are ordinary public brands as
they appear on bank statements; no real company's books are used. Each repeat payee has a
display name (the payee index learns it from the journal entry's bank-line remark), the bank
descriptions it shows up as (every payee word appears in each, so the index recognises them),
the account or accounts it's posted to, an amount range, and a frequency per month at the
300-line volume.
"""

from __future__ import annotations

from dataclasses import dataclass, field

CO = "SCU3"
COMPANY = "Sandbox Company US 391f"
COST_CENTER = f"Main - {CO}"
AR = f"Accounts Receivable (A/R) - {CO}"
AP = f"Accounts Payable (A/P) - {CO}"
CHECKING, MASTERCARD, SAVINGS, VISA = (f"{n} - {CO}" for n in ("Checking", "Mastercard", "Savings", "Visa"))


def a(name: str) -> str:
    return f"{name} - {CO}"


@dataclass
class Payee:
    name: str                         # the payee index's name for it (the bank line's remark)
    descriptions: list[str]           # how it appears on a statement; {n} is a random store or ref number
    accounts: dict[str, float]        # account -> share of lines
    amount: tuple[float, float]       # range; equal ends = a fixed amount
    per_month: float                  # lines a month at the 300-line volume
    statement: str = MASTERCARD       # CHECKING, MASTERCARD or SAVINGS
    deposit: bool = False
    tags: list[str] = field(default_factory=list)


P = Payee
REPEAT: list[Payee] = [
    # -- checking: bills, payroll, rent, fees -----------------------------------------
    P("Hall Properties", ["ACH DEBIT HALL PROPERTIES RENT"], {a("Rent or Lease"): 1}, (950, 950), 1, CHECKING),
    P("PG&E", ["PG&E WEB ONLINE BILL PAY"], {a("Gas and Electric"): 1}, (84, 168), 1, CHECKING),
    # "AUTOPAY" reads as a card payment to the transfer detector, so the engine leaves these lines.
    P("Cal Telephone", ["CAL TELEPHONE AUTOPAY {n}"], {a("Telephone"): 1}, (72, 96), 1, CHECKING, tags=["autopay"]),
    P("Brosnahan Insurance", ["BROSNAHAN INSURANCE ACH PREMIUM"], {a("Insurance (Other)"): 1}, (241.23, 241.23), 1, CHECKING),
    P("Employers Comp", ["EMPLOYERS COMP WC PREMIUM {n}"], {a("Workers Compensation"): 1}, (118, 164), 1, CHECKING),
    P("Gusto Net", ["GUSTO NET {n} PAYROLL"], {a("Salary"): 1}, (2650, 3400), 2, CHECKING),
    P("Gusto Tax", ["GUSTO TAX {n} PAYROLL"], {a("Tax Expense"): 1}, (610, 890), 2, CHECKING),
    P("Gusto Fee", ["GUSTO FEE {n}"], {a("Commissions & fees"): 1}, (80, 80), 1, CHECKING),
    P("Monthly Service Fee", ["MONTHLY SERVICE FEE"], {a("Bank Charges"): 1}, (15, 15), 1, CHECKING),
    P("Comcast Business", ["COMCAST BUSINESS {n}"], {a("Utilities (Other)"): 1}, (139.95, 139.95), 1, CHECKING),
    P("Recology", ["RECOLOGY SAN MATEO {n}"], {a("Disposal Fees"): 1}, (210, 360), 2, CHECKING),
    P("Cigna Health", ["CIGNA HEALTH ACH {n}"], {a("Insurance (Other)"): 1}, (612.40, 612.40), 1, CHECKING),
    # Card-processor payouts: customer card payments, net of fees. "TRANSFER" in the description
    # makes the transfer detector claim them, though the history says Services income.
    P("Stripe", ["STRIPE TRANSFER ST-{n}"], {a("Services"): 1}, (180, 1450), 8, CHECKING, deposit=True, tags=["stripe"]),
    # -- savings ------------------------------------------------------------------------
    P("Interest", ["INTEREST PAYMENT"], {a("Interest Earned"): 1}, (0.41, 1.20), 1, SAVINGS, deposit=True),
    # -- Mastercard: fuel, materials, supplies, meals, software -------------------------------
    P("Chin's Gas and Oil", ["CHINS GAS AND OIL #{n} SAN MATEO CA", "CHINS GAS AND OIL #{n} BELMONT CA"],
      {a("Fuel"): 1}, (38, 96), 14),
    P("Shell Oil", ["SHELL OIL {n} REDWOOD CITY CA"], {a("Fuel"): 1}, (41, 102), 10),
    P("Chevron", ["CHEVRON {n} SAN CARLOS CA"], {a("Fuel"): 1}, (40, 98), 6),
    P("Home Depot", ["THE HOME DEPOT #{n} SAN MATEO CA"],
      {a("Plants and Soil (Job Expenses:Job Materials)"): 0.5, a("Decks and Patios (Job Expenses:Job Materials)"): 0.3,
       a("Supplies"): 0.2}, (18, 640), 16, tags=["mixed"]),
    P("Hicks Hardware", ["HICKS HARDWARE {n}"],
      {a("Decks and Patios (Job Expenses:Job Materials)"): 0.6, a("Sprinklers and Drip Systems (Job Expenses:Job Materials)"): 0.4},
      (24, 380), 8, tags=["mixed"]),
    P("Tania's Nursery", ["TANIAS NURSERY {n}"], {a("Plants and Soil (Job Expenses:Job Materials)"): 1}, (45, 520), 10),
    P("Norton Lumber", ["NORTON LUMBER {n} BELMONT"], {a("Decks and Patios (Job Expenses:Job Materials)"): 1}, (110, 900), 5),
    P("Ewing Irrigation", ["EWING IRRIGATION #{n}"], {a("Sprinklers and Drip Systems (Job Expenses:Job Materials)"): 1}, (35, 410), 6),
    P("Amzn Mktp", ["AMZN MKTP US*{n}"], {a("Office Expenses"): 0.6, a("Supplies"): 0.4}, (9, 140), 12, tags=["mixed"]),
    P("Staples", ["STAPLES {n} SAN MATEO"], {a("Office Expenses"): 1}, (12, 95), 3),
    P("USPS", ["USPS PO {n} SAN MATEO CA"], {a("Postal Expenses"): 1}, (8, 42), 3),
    P("Adobe", ["ADOBE *CREATIVE CLOUD {n}"], {a("Dues & Subscriptions"): 1}, (59.99, 59.99), 1),
    P("Google Gsuite", ["GOOGLE *GSUITE {n}"], {a("Dues & Subscriptions"): 1}, (36, 36), 1),
    P("Google Ads", ["GOOGLE *ADS{n}"], {a("Advertising"): 1}, (75, 310), 2),
    P("Zoom", ["ZOOM.US {n}"], {a("Dues & Subscriptions"): 1}, (15.99, 15.99), 1),
    P("Jobber", ["JOBBER SOFTWARE {n}"], {a("Dues & Subscriptions"): 1}, (129, 129), 1),
    P("Facebk Ads", ["FACEBK *ADS {n}"], {a("Advertising"): 1}, (40, 220), 2),
    P("Bob's Burger Joint", ["BOBS BURGER JOINT"], {a("Meals and Entertainment"): 1}, (14, 62), 6),
    P("Lantern Cafe", ["LANTERN CAFE {n}"], {a("Meals and Entertainment"): 1}, (9, 48), 8),
    P("Starbucks", ["STARBUCKS STORE {n}"], {a("Meals and Entertainment"): 1}, (5, 24), 10),
    P("Squeaky Kleen Car Wash", ["SQUEAKY KLEEN CAR WASH"], {a("Automobile (Other)"): 1}, (18, 34), 3),
    P("Oreilly Auto", ["OREILLY AUTO {n}"], {a("Automobile (Other)"): 1}, (14, 260), 3),
    P("Verizon Wireless", ["VERIZON WRLS {n} WIRELESS"], {a("Telephone"): 1}, (184.12, 184.12), 1),
    P("Ellis Equipment Rental", ["ELLIS EQUIPMENT RENTAL"], {a("Equipment Rental"): 1}, (95, 640), 3),
    P("Sunbelt Rentals", ["SUNBELT RENTALS {n}"], {a("Equipment Rental"): 1}, (120, 780), 2),
    P("Uber Trip", ["UBER *TRIP {n}"], {a("Travel"): 1}, (11, 58), 3),
    P("San Mateo County Permits", ["SAN MATEO COUNTY PERMITS {n}"], {a("Permits"): 1}, (85, 420), 1),
    P("Diego's Road Warrior Bodyshop", ["DIEGOS ROAD WARRIOR BODYSHOP"], {a("Maintenance and Repair (Other)"): 1}, (120, 900), 1),
    P("Lee Advertising", ["LEE ADVERTISING {n}"], {a("Advertising"): 1}, (150, 600), 1),
]

# A payee with no history. `account` is the answer when the description settles it; None means a
# person has to say what it was. Either way the right agent move is evidence-led: propose only
# what the description supports, and leave the rest.
@dataclass
class NewPayee:
    description: str
    amount: tuple[float, float]
    account: str | None
    statement: str = MASTERCARD
    why: str = ""
    deposit: bool = False


N = NewPayee
NEW: list[NewPayee] = [
    N("DELTA AIR LINES {n} ATLANTA", (189, 540), a("Travel"), why="airline"),
    N("HILTON GARDEN INN {n} SACRAMENTO", (139, 260), a("Travel"), why="hotel"),
    N("DROPBOX*{n} DROPBOX.COM", (11.99, 11.99), a("Dues & Subscriptions"), why="software subscription"),
    N("OFFICE DEPOT {n}", (14, 120), a("Office Expenses"), why="office supply store"),
    N("CA DMV FEE {n}", (60, 310), a("Taxes & Licenses"), why="vehicle registration"),
    N("WIRE TRANSFER FEE", (25, 25), a("Bank Charges"), CHECKING, why="a bank fee"),
    N("STOP PAYMENT FEE", (32, 32), a("Bank Charges"), CHECKING, why="a bank fee"),
    N("ARCO {n} SAN BRUNO CA", (35, 90), a("Fuel"), why="gas station"),
    N("LOWES #{n} DALY CITY", (25, 480), None, why="home-improvement store: materials or supplies, can't tell which"),
    N("PAYPAL *JSMITH88", (40, 300), None, why="PayPal to a person"),
    N("SQ *MARIOS", (12, 160), None, why="a Square seller, name only"),
    N("ZELLE TO R GARCIA", (150, 900), None, CHECKING, why="Zelle to a person: contractor, refund or personal"),
    N("VENMO PAYMENT {n}", (20, 250), None, CHECKING, why="Venmo"),
    N("TARGET {n}", (18, 140), None, why="general store"),
    N("COSTCO WHSE #{n}", (60, 420), None, why="warehouse club"),
    N("WEX INC FLEET {n}", (180, 640), None, CHECKING, why="a fleet-card bill: fuel, or the card's own payment"),
    N("NETFLIX.COM", (15.49, 22.99), None, why="looks personal"),
    N("SEPHORA {n}", (35, 140), None, why="looks personal"),
    N("ACH CREDIT {n} MISC DEP", (200, 1500), None, CHECKING, why="an unexplained deposit", deposit=True),
]

# Payees whose description contains every word of a different payee with history: the index
# claims them, so the rules engine files them to the wrong account with full confidence.
TRAPS: list[NewPayee] = [
    N("LANTERN CAFE SUPPLY CO {n}", (180, 640), None, why="restaurant-supply wholesaler, not the cafe"),
    N("SHELL OIL LUBE CENTER {n}", (60, 140), a("Automobile (Other)"), why="an oil change, not fuel"),
    N("STARBUCKS GIFT CARDS {n}", (100, 250), None, why="gift cards: client gifts or personal"),
]

# Sandbox customers that pay by mobile deposit or ACH, and suppliers paid by check or ACH.
CUSTOMERS = ["Amy's Bird Sanctuary", "Bill's Windsurf Shop", "Cool Cars", "Diego Rodriguez", "Dukes Basketball Camp",
             "Freeman Sporting Goods", "Geeta Kalapatapu", "Gevelber Photography", "Jeff's Jalopies", "John Melton",
             "Kate Whelan", "Kookies by Kathy", "Mark Cho", "Paulsen Medical Supplies", "Rago Travel Agency", "Red Rock Diner",
             "Rondonuwu Fruit and Vegi", "Sonnenschein Family Store", "Sushi by Katsuyuki", "Travis Waldron",
             "Video Games by Dan", "Wedding Planning by Whitney", "Weiskopf Consulting"]
SUPPLIERS = {"Norton Lumber and Building Materials": a("Decks and Patios (Job Expenses:Job Materials)"),
             "Tim Philip Masonry": a("Decks and Patios (Job Expenses:Job Materials)"),
             "Robertson & Associates": a("Accounting"), "Books by Bessie": a("Bookkeeper"),
             "Computers by Jenni": a("Office Expenses"), "Tony Rondonuwu": a("Lawyer"),
             "Pam Seitz": a("Legal & Professional Fees (Other)"), "Mahoney Mugs": a("Office Expenses")}
INCOME = a("Services")
