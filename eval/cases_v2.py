"""The v2 case set: what each case is, and the rule that sets its label.

`python eval/build_cases.py --version v2` turns this into eval/v2/cases/*.jsonl. Nothing here calls a
model, and no label comes from one. Labels are set by construction:

- same_payee and voucher_match: each party below has bank-description variants that ARE that party
  (label yes) and look-alikes that are a different business (label no). A variant's wrapper (a card
  prefix, an ACH suffix, a store number) never changes who the payee is, so it never changes the label.
- is_transfer: each description names what is on the other side (a savings account, a card issuer, a
  card network, PayPal, a loan, a vendor). The label is computed from that and from the company's own
  account list in the case, by one rule stated in the question (`transfer_label` below).
- account_for_new_payee: each line is written with the one account it belongs to in this chart.

Parties come from the Intuit QBO sandbox company (26 vendors, 29 customers; see the snapshot note in
README.md), plus invented local businesses, plus national chains as merchants. No real company's books.

Difficulty, tagged on every case by the case author (an AI agent), by a fixed definition (README.md has it in full):
- a "yes" is easy when the payee's distinctive name appears whole and in order; hard when it is
  abbreviated, truncated, squashed, an acronym, or buried in a processor format;
- a "no" is easy when it shares no distinctive word with the payee; hard when it shares a distinctive
  word, or is in the same trade and shares any word.
"""
import random

SEED = 20261125

# --- wrappers: how banks print a payee, by kind of business -----------------------------------------
# A wrapper adds what the bank or the card processor adds. It never names a different business.
WRAP_OUT = {
    "retail": ["{b}", "POS PURCHASE {b}", "CHECKCARD 1102 {b}", "DEBIT CARD PURCHASE {b}",
               "PURCHASE AUTHORIZED ON 11/02 {b} S386306599 CARD 1102", "{b} SAN MATEO CA", "POS DEBIT {b} 11/02"],
    "restaurant": ["{b}", "SQ *{b}", "TST* {b}", "POS DEBIT {b}", "CHECKCARD 1102 {b}", "{b} SAN MATEO CA"],
    "trade": ["{b}", "SQ *{b}", "IN *{b}", "POS DEBIT {b}", "CHECKCARD 1102 {b}", "BILL PAY {b}"],
    "utility": ["{b} ACH PMT", "{b} WEB PMT", "{b} AUTOPAY", "ACH DEBIT {b}", "{b} DES:BILL PAY ID:XXXXX88211 PPD",
                "ONLINE BILL PAY {b}"],
    "service": ["{b} ACH PMT", "ACH DEBIT {b}", "BILL PAY {b}", "IN *{b}", "{b} ONLINE PMT", "{b}"],
    "insurer": ["{b} ACH PMT", "{b} PREM ACH", "ACH DEBIT {b}", "{b} DES:INS PREM ID:XXXXX4410 PPD", "{b} AUTOPAY"],
    "gov": ["{b}", "ACH DEBIT {b}", "{b} TAX PMT", "{b} DES:TAX PAYMNT ID:XXXXX77120 CCD"],
    "person": ["ZELLE TO {b}", "ZELLE PAYMENT TO {b} CONF# 7FQ2X", "VENMO *{b}", "BILL PAY {b}", "ONLINE PMT TO {b}"],
    "online": ["{b}", "PAYPAL *{b}", "{b} 800-555-0142 CA"],
}
WRAP_IN = {
    "customer": ["DEPOSIT {b}", "ACH CREDIT {b}", "{b} ACH CREDIT", "REMOTE DEPOSIT {b}", "WIRE TRANSFER IN {b}",
                 "ORIG CO NAME:{b} CO ENTRY DESCR:PAYMENT SEC:CCD", "{b} DES:VENDOR PMT ID:XXXXX3391 CCD"],
    "customer_person": ["ZELLE FROM {b}", "ZELLE PAYMENT FROM {b} CONF# 9KX2M", "MOBILE DEPOSIT {b}", "DEPOSIT {b}"],
}
INBOUND = {"customer", "customer_person"}


def wrap(body, kind, key):
    """A body starting with '=' is already a full bank description. Otherwise a wrapper for its kind,
    picked by a seeded hash of the case key so a rebuild gives the same text."""
    if body.startswith("="):
        return body[1:]
    table = WRAP_IN if kind in INBOUND else WRAP_OUT
    return random.Random(f"{SEED}:{key}").choice(table[kind]).format(b=body)


# --- parties -------------------------------------------------------------------------------------------
# (past payee or party name, kind, source, yes-variants, look-alikes)
# yes-variant: (body, difficulty, note). look-alike: (body, kind, difficulty, note).
# source: "sandbox vendor", "sandbox customer", "invented", "chain".
PARTIES = [
    # ---- sandbox vendors ----
    ("Bob's Burger Joint", "restaurant", "sandbox vendor",
     [("BOBS BURGER JOINT", "easy", "apostrophe dropped"), ("BOBS BURGER JOI", "hard", "truncated"),
      ("BOB'S BURGER JNT", "hard", "abbreviated")],
     [("BOBS DISCOUNT FURNITURE", "retail", "hard", "shared first word"), ("BURGER KING #4412", "restaurant", "hard", "same trade, shared word"),
      ("BOBS BIG BOY #12", "restaurant", "hard", "same trade, shared first word")]),
    ("Books by Bessie", "service", "sandbox vendor",
     [("BOOKS BY BESSIE", "easy", "exact"), ("BOOKSBYBESSIE", "hard", "squashed")],
     [("BOOKS INC SAN MATEO", "retail", "hard", "shared word"), ("BESSIES DINER", "restaurant", "hard", "shared name")]),
    ("Brosnahan Insurance Agency", "insurer", "sandbox vendor",
     [("BROSNAHAN INS AGCY", "hard", "abbreviated"), ("BROSNAHAN INSURANCE AG", "hard", "truncated"),
      ("BROSNAHAN INSURANCE AGENCY", "easy", "exact")],
     [("FARMERS INS AGCY DALY CITY", "insurer", "hard", "same trade, shared words"), ("BROSNAHAN PLUMBING", "trade", "hard", "shared surname"),
      ("STATE FARM INSURANCE", "insurer", "hard", "same trade, shared word")]),
    ("Cal Telephone", "utility", "sandbox vendor",
     [("CAL TELEPHONE", "easy", "exact"), ("CALTEL", "hard", "squashed abbreviation"), ("CAL TEL CO", "hard", "abbreviated")],
     [("CAL WATER SERVICE", "utility", "hard", "shared prefix, both utilities"), ("PACIFIC TELEPHONE SUPPLY", "trade", "hard", "shared trade word"),
      ("CALTRAIN TICKET MACHINE", "retail", "easy", "shares letters only")]),
    ("Chin's Gas and Oil", "retail", "sandbox vendor",
     [("CHINS GAS AND OIL #4471", "easy", "store number"), ("CHIN'S GAS & OIL", "easy", "& for and"),
      ("CHINS GAS OIL SAN MATEO", "hard", "and dropped, city")],
     [("PGE GAS AND ELECTRIC", "utility", "hard", "collision on GAS AND"), ("SHELL OIL 57442", "retail", "hard", "same trade, shared word"),
      ("CHINS KITCHEN", "restaurant", "hard", "shared name"), ("CHEVRON 0091234", "retail", "easy", "same trade, no shared word")]),
    ("Cigna Health Care", "insurer", "sandbox vendor",
     [("CIGNA HLTHCARE", "hard", "abbreviated"), ("CIGNA HEALTHCARE", "easy", "words joined"), ("CIGNA", "hard", "brand alone")],
     [("HEALTH NET OF CA", "insurer", "hard", "same trade, shared word"), ("KAISER HEALTH PLAN", "insurer", "hard", "same trade, shared word")]),
    ("Computers by Jenni", "service", "sandbox vendor",
     [("=PAYPAL *COMPUTERSBYJ", "hard", "PayPal, squashed and truncated"), ("COMPUTERS BY JENNI", "easy", "exact"),
      ("=SQ *COMPUTERS BY JENN", "hard", "Square, truncated")],
     [("COMPUTERS PLUS REPAIR", "trade", "hard", "same trade, shared word"), ("JENNIS NAIL SPA", "trade", "hard", "shared name")]),
    ("Diego's Road Warrior Bodyshop", "trade", "sandbox vendor",
     [("DIEGOS ROAD WARRIOR BODY", "hard", "truncated"), ("DIEGO'S RD WARRIOR BODYSHOP", "hard", "abbreviated"),
      ("DIEGOS ROAD WARRIOR BODYSHOP", "easy", "apostrophe dropped")],
     [("DIEGOS TAQUERIA", "restaurant", "hard", "shared name"), ("WARRIOR AUTO BODY", "trade", "hard", "same trade, shared words"),
      ("ROAD RUNNER TOWING", "trade", "hard", "related trade, shared word")]),
    ("EDD", "gov", "sandbox vendor",
     [("EDD DE 88 PAYMENT", "easy", "EDD payroll tax form"), ("=CA EMPLOYMENT DEVELOPMEN EDD EFTPMT", "hard", "spelled out, truncated"),
      ("EDD EFTPMT", "easy", "electronic payment")],
     [("EDDIE BAUER #0312", "retail", "hard", "prefix collision"), ("EDDYS DONUTS", "restaurant", "hard", "prefix collision"),
      ("FRANCHISE TAX BD", "gov", "easy", "another state tax agency")]),
    ("Ellis Equipment Rental", "trade", "sandbox vendor",
     [("ELLIS EQUIP RENTAL", "hard", "abbreviated"), ("ELLIS EQUIPMENT RENT", "hard", "truncated"), ("ELLIS EQUIPMENT RENTAL", "easy", "exact")],
     [("ELLIS ISLAND CAFE", "restaurant", "hard", "shared name"), ("SUNBELT RENTALS #422", "trade", "hard", "same trade, shared word"),
      ("UNITED RENTALS 0412", "trade", "hard", "same trade, shared word")]),
    ("Hall Properties", "service", "sandbox vendor",
     [("HALL PROPERTIES RENT", "easy", "memo"), ("HALL PROPERTIES LLC", "easy", "suffix"), ("HALL PROP MGMT", "hard", "abbreviated")],
     [("HALL OF FAME SPORTS BAR", "restaurant", "hard", "shared word"), ("PENINSULA PROPERTIES", "service", "hard", "same trade, shared word"),
      ("HALLMARK STORE 0221", "retail", "hard", "prefix collision")]),
    ("Hicks Hardware", "retail", "sandbox vendor",
     [("HICKS HARDWRE", "hard", "typo"), ("HICKS HDWE #2", "hard", "abbreviation, store number"), ("HICKS HARDWARE", "easy", "exact")],
     [("HICKS PLUMBING & HEATING", "trade", "hard", "shared name, related trade"), ("ACE HARDWARE SAN MATEO", "retail", "hard", "same trade, shared word"),
      ("ORCHARD SUPPLY HDWE", "retail", "hard", "same trade, shared abbreviation")]),
    ("Lee Advertising", "service", "sandbox vendor",
     [("LEE ADVERTISING INC", "easy", "suffix"), ("LEE ADV", "hard", "abbreviated")],
     [("LEES SANDWICHES #12", "restaurant", "hard", "shared name"), ("YELP ADVERTISING", "online", "hard", "same trade, shared word"),
      ("LEE TIRE & AUTO", "trade", "hard", "shared name")]),
    ("Mahoney Mugs", "online", "sandbox vendor",
     [("MAHONEY MUGS", "easy", "exact"), ("=SP * MAHONEYMUGS", "hard", "Shopify, squashed")],
     [("MAHONEYS PUB & GRILL", "restaurant", "hard", "shared name"), ("MUGS N MORE GIFTS", "retail", "hard", "shared word")]),
    ("Met Life Dental", "insurer", "sandbox vendor",
     [("MET LIFE DENTAL", "easy", "exact"), ("METLIFE DENTAL", "hard", "words joined")],
     [("DELTA DENTAL OF CA", "insurer", "hard", "same trade, shared word")]),
    ("National Eye Care", "service", "sandbox vendor",
     [("NATIONAL EYE CARE", "easy", "exact"), ("NATL EYE CARE", "hard", "abbreviated")],
     [("NATIONAL CAR RENTAL SFO", "retail", "hard", "shared word"), ("PACIFIC EYE CARE", "service", "hard", "same trade, shared words")]),
    ("Norton Lumber and Building Materials", "retail", "sandbox vendor",
     [("NORTON LUMBER & BLDG MATL", "hard", "abbreviated"), ("NORTON LUMBER", "easy", "short form"), ("NORTON LMBR BLDG", "hard", "abbreviated")],
     [("=NORTONLIFELOCK *SUBSCR", "online", "hard", "shared brand word"), ("SAN MATEO LUMBER", "retail", "hard", "same trade, shared word")]),
    ("PG&E", "utility", "sandbox vendor",
     [("PG&E", "easy", "exact"), ("PGANDE", "hard", "BofA's spelling"), ("PACIFIC GAS & ELECTRIC CO", "hard", "acronym spelled out"),
      ("PGE", "hard", "ampersand dropped")],
     [("SDG&E", "utility", "hard", "same trade, similar acronym"), ("PGA TOUR SUPERSTORE", "retail", "hard", "prefix collision"),
      ("CAL WATER SERVICE", "utility", "easy", "another utility")]),
    ("Pam Seitz", "person", "sandbox vendor",
     [("PAM SEITZ", "easy", "exact"), ("SEITZ PAMELA", "hard", "reordered, full first name")],
     [("PAMS PET GROOMING", "trade", "hard", "shared first name"), ("SEITZ ROOFING", "trade", "hard", "shared surname")]),
    ("Robertson & Associates", "service", "sandbox vendor",
     [("ROBERTSON & ASSOC CPA", "hard", "abbreviated"), ("ROBERTSON AND ASSOCIATES", "easy", "and for &")],
     [("ROBERTSON TIRE SERVICE", "trade", "hard", "shared name"), ("MILLER & ASSOCIATES", "service", "hard", "same trade, shared word")]),
    ("Squeaky Kleen Car Wash", "trade", "sandbox vendor",
     [("SQUEAKY KLEEN CAR WAS", "hard", "truncated"), ("SQUEAKY KLEEN CAR WASH", "easy", "exact")],
     [("SQUEAKY CLEAN LAUNDROMAT", "trade", "hard", "near-homophone, cleaning trade"), ("SPARKLE CAR WASH", "trade", "hard", "same trade, shared words")]),
    ("Tania's Nursery", "trade", "sandbox vendor",
     [("TANIAS NURSERY", "easy", "apostrophe dropped"), ("=SQ *TANIA'S NURSERY HALF MOON BAY", "easy", "Square, city"),
      ("TANIAS NURS", "hard", "truncated")],
     [("TANIAS HAIR STUDIO", "trade", "hard", "shared name"), ("SAN MATEO GARDEN NURSERY", "trade", "hard", "same trade, shared word"),
      ("ORCHARD NURSERY & FLORIST", "trade", "hard", "same trade, shared word")]),
    ("Tim Philip Masonry", "trade", "sandbox vendor",
     [("TIM PHILIP MASONRY", "easy", "exact"), ("TIM PHILIP MASNRY", "hard", "abbreviated")],
     [("BAY AREA MASONRY", "trade", "hard", "same trade, shared word"), ("TIM HORTONS #0098", "restaurant", "hard", "shared first name")]),
    ("Tony Rondonuwu", "person", "sandbox vendor",
     [("TONY RONDONUWU", "easy", "exact"), ("RONDONUWU TONY", "hard", "reordered")],
     [("TONY ROMAS RIBS", "restaurant", "hard", "shared first name")]),
    ("United States Treasury", "gov", "sandbox vendor",
     [("US TREASURY 220 EFTPS", "hard", "EFTPS, abbreviated"), ("UNITED STATES TREASURY", "easy", "exact"), ("US TREAS TAX PMT", "hard", "abbreviated")],
     [("USPS PO 0571230404", "retail", "hard", "both federal, shared US"), ("US BANK CARD PMT", "service", "hard", "shared US")]),
    ("Fidelity", "service", "sandbox vendor", [], []),
    # ---- sandbox customers (money in) ----
    ("Amy's Bird Sanctuary", "customer", "sandbox customer",
     [("AMYS BIRD SANCTUARY", "easy", "apostrophe dropped"), ("AMYS BIRD SANCT", "hard", "truncated")],
     [("AMYS KITCHEN INC", "customer", "hard", "shared name"), ("BIRD RESCUE CENTER", "customer", "hard", "shared word")]),
    ("Barnett Design", "customer", "sandbox customer",
     [("BARNETT DESIGN", "easy", "exact"), ("BARNETT DSGN", "hard", "abbreviated")],
     [("DESIGN WITHIN REACH", "customer", "hard", "shared word")]),
    ("Bill's Windsurf Shop", "customer", "sandbox customer",
     [("BILLS WINDSURF SHOP", "easy", "apostrophe dropped"), ("BILLS WINDSURF", "easy", "short form")],
     [("BILLS AUTO REPAIR", "customer", "hard", "shared name"), ("WINDSURF BAY RENTALS", "customer", "hard", "same trade, shared word")]),
    ("Cool Cars", "customer", "sandbox customer",
     [("COOL CARS", "easy", "exact"), ("COOL CARS INC", "easy", "suffix")],
     [("JEFFS JALOPIES", "customer", "easy", "another car customer, no shared word"), ("COOL BEANS CAFE", "customer", "hard", "shared word")]),
    ("Diego Rodriguez", "customer_person", "sandbox customer",
     [("DIEGO RODRIGUEZ", "easy", "exact"), ("RODRIGUEZ DIEGO", "hard", "reordered")],
     [("DIEGO RAMIREZ", "customer_person", "hard", "shared first name"), ("MARIA RODRIGUEZ", "customer_person", "hard", "shared surname")]),
    ("Dukes Basketball Camp", "customer", "sandbox customer",
     [("DUKES BASKETBALL CAMP", "easy", "exact"), ("DUKES BBALL CAMP", "hard", "abbreviated")],
     [("DUKE UNIVERSITY", "customer", "hard", "near-identical word")]),
    ("Dylan Sollfrank", "customer_person", "sandbox customer",
     [("DYLAN SOLLFRANK", "easy", "exact"), ("SOLLFRANK DYLAN", "hard", "reordered")],
     [("DYLAN SOLLER", "customer_person", "hard", "shared first name, similar surname")]),
    ("Freeman Sporting Goods", "customer", "sandbox customer",
     [("FREEMAN SPORTING GDS", "hard", "abbreviated"), ("FREEMAN SPORTING GOODS", "easy", "exact"), ("FREEMAN SPRTG", "hard", "abbreviated, truncated")],
     [("FREEMAN AUTO BODY", "customer", "hard", "shared name"), ("BIG 5 SPORTING GOODS", "customer", "hard", "same trade, shared words")]),
    ("Geeta Kalapatapu", "customer_person", "sandbox customer",
     [("GEETA KALAPATAPU", "easy", "exact"), ("G KALAPATAPU", "hard", "initial")],
     [("GEETA SHARMA", "customer_person", "hard", "shared first name")]),
    ("Gevelber Photography", "customer", "sandbox customer",
     [("GEVELBER PHOTO", "hard", "truncated"), ("GEVELBER PHOTOGRAPHY", "easy", "exact")],
     [("SAN MATEO PHOTOGRAPHY", "customer", "hard", "same trade, shared word")]),
    ("Jeff's Jalopies", "customer", "sandbox customer",
     [("JEFFS JALOPIES", "easy", "apostrophe dropped"), ("JEFF'S JALOPIES LLC", "easy", "suffix")],
     [("JEFFS PLUMBING", "customer", "hard", "shared name"), ("COOL CARS", "customer", "easy", "another car customer, no shared word")]),
    ("John Melton", "customer_person", "sandbox customer",
     [("JOHN MELTON", "easy", "exact"), ("MELTON JOHN", "hard", "reordered")],
     [("JOHN MILTON", "customer_person", "hard", "one letter off"), ("SARAH MELTON", "customer_person", "hard", "shared surname")]),
    ("Kate Whelan", "customer_person", "sandbox customer",
     [("KATE WHELAN", "easy", "exact"), ("K WHELAN", "hard", "initial")],
     [("SEAN WHELAN", "customer_person", "hard", "shared surname"), ("KATE WILSON", "customer_person", "hard", "shared first name")]),
    ("Kookies by Kathy", "customer", "sandbox customer",
     [("KOOKIES BY KATHY", "easy", "exact"), ("KOOKIESBYKATHY", "hard", "squashed")],
     [("COOKIES BY DESIGN", "customer", "hard", "same trade, homophone and shared word")]),
    ("Mark Cho", "customer_person", "sandbox customer",
     [("MARK CHO", "easy", "exact"), ("CHO MARK", "hard", "reordered")],
     [("MARK CHOI", "customer_person", "hard", "one letter longer surname")]),
    ("Paulsen Medical Supplies", "customer", "sandbox customer",
     [("PAULSEN MEDICAL SUPPL", "hard", "truncated"), ("PAULSEN MED SUPPLIES", "hard", "abbreviated"), ("PAULSEN MEDICAL SUPPLIES", "easy", "exact")],
     [("PENINSULA MEDICAL SUPPLY", "customer", "hard", "same trade, shared words")]),
    ("Pye's Cakes", "customer", "sandbox customer",
     [("PYES CAKES", "easy", "apostrophe dropped")],
     [("PIES AND CAKES BAKERY", "customer", "hard", "same trade, homophone")]),
    ("Rago Travel Agency", "customer", "sandbox customer",
     [("RAGO TRAVEL AGCY", "hard", "abbreviated"), ("RAGO TRAVEL", "easy", "short form")],
     [("AAA TRAVEL AGENCY", "customer", "hard", "same trade, shared words")]),
    ("Red Rock Diner", "customer", "sandbox customer",
     [("RED ROCK DINER", "easy", "exact"), ("RED ROCK DINR", "hard", "abbreviated")],
     [("RED ROBIN #0412", "customer", "hard", "same trade, shared word"), ("RED ROCK CANYON TOURS", "customer", "hard", "shared words")]),
    ("Shara Barnett", "customer_person", "sandbox customer",
     [("SHARA BARNETT", "easy", "exact"), ("S BARNETT", "hard", "initial")],
     [("SHARON BARNES", "customer_person", "hard", "similar first and last name")]),
    ("Sonnenschein Family Store", "customer", "sandbox customer",
     [("SONNENSCHEIN FAMILY STORE", "easy", "exact"), ("SONNENSCHEIN FAM STR", "hard", "abbreviated")],
     [("FAMILY DOLLAR STORE", "customer", "hard", "shared words")]),
    ("Sushi by Katsuyuki", "customer", "sandbox customer",
     [("SUSHI BY KATSUYUKI", "easy", "exact"), ("SUSHI BY KATSUYU", "hard", "truncated")],
     [("SUSHI BOAT SAN MATEO", "customer", "hard", "same trade, shared word")]),
    ("Travis Waldron", "customer_person", "sandbox customer",
     [("TRAVIS WALDRON", "easy", "exact"), ("WALDRON TRAVIS", "hard", "reordered")],
     [("TRAVIS WALTON", "customer_person", "hard", "shared first name, similar surname")]),
    ("Video Games by Dan", "customer", "sandbox customer",
     [("VIDEO GAMES BY DAN", "easy", "exact"), ("VIDEOGAMESBYDAN", "hard", "squashed")],
     [("GAMESTOP #4412", "customer", "hard", "same trade, shared word")]),
    ("Wedding Planning by Whitney", "customer", "sandbox customer",
     [("WEDDING PLANNING BY WHIT", "hard", "truncated"), ("WEDDING PLANNING BY WHITNEY", "easy", "exact")],
     [("WHITNEY FLORAL DESIGN", "customer", "hard", "shared name")]),
    ("Weiskopf Consulting", "customer", "sandbox customer",
     [("WEISKOPF CONSULTING", "easy", "exact"), ("WEISKOPF CNSLTG", "hard", "abbreviated")],
     [("WEISS CONSULTING GROUP", "customer", "hard", "same trade, similar name")]),
    # ---- invented local vendors ----
    ("Peninsula Irrigation Supply", "trade", "invented",
     [("PENINSULA IRRIGATION SUP", "hard", "truncated"), ("PENINSULA IRRIGATION SUPPLY", "easy", "exact"), ("PENN IRRIG SUPPLY", "hard", "abbreviated")],
     [("PENINSULA PLUMBING SUPPLY", "trade", "hard", "same region word and trade word"), ("EWING IRRIGATION #12", "trade", "hard", "same trade, shared word")]),
    ("Coastside Propane", "utility", "invented",
     [("COASTSIDE PROPANE", "easy", "exact"), ("COASTSIDE PROPANE INC", "easy", "suffix")],
     [("COASTSIDE SCAVENGER", "utility", "hard", "shared distinctive word"), ("AMERIGAS PROPANE", "utility", "hard", "same trade, shared word")]),
    ("Redwood Rock and Stone", "trade", "invented",
     [("REDWOOD ROCK & STONE", "easy", "& for and"), ("REDWOOD ROCK STN", "hard", "abbreviated")],
     [("REDWOOD CITY TOYOTA", "retail", "hard", "shared word"), ("STONE MOUNTAIN ROCK YARD", "trade", "hard", "same trade, shared words")]),
    ("Bayshore Tree Care", "trade", "invented",
     [("BAYSHORE TREE CARE", "easy", "exact"), ("BAYSHORE TREE", "easy", "short form")],
     [("BAYSHORE CAR WASH", "trade", "hard", "shared distinctive word"), ("DAVEY TREE EXPERT CO", "trade", "hard", "same trade, shared word")]),
    ("Golden Gate Fleet Service", "trade", "invented",
     [("GOLDEN GATE FLEET SVC", "hard", "abbreviated"), ("GOLDEN GATE FLEET SERVICE", "easy", "exact")],
     [("GOLDEN GATE BRIDGE TOLL", "gov", "hard", "shared words"), ("GOLDEN GATE FIELDS", "restaurant", "hard", "shared words")]),
    ("Half Moon Bay Feed & Fuel", "retail", "invented",
     [("HALF MOON BAY FEED & FUE", "hard", "truncated"), ("HMB FEED & FUEL", "hard", "town initialism")],
     [("HALF MOON BAY BREWING", "restaurant", "hard", "shared town name"), ("HALF MOON BAY NURSERY", "trade", "hard", "shared town name")]),
    ("El Camino Tire & Brake", "trade", "invented",
     [("EL CAMINO TIRE & BRAKE", "easy", "exact"), ("EL CAMINO TIRE BRK", "hard", "abbreviated")],
     [("EL CAMINO HOSPITAL", "retail", "hard", "shared street name"), ("BIG O TIRES #2241", "trade", "hard", "same trade, shared word")]),
    ("Sequoia Equipment Repair", "trade", "invented",
     [("SEQUOIA EQUIP REPAIR", "hard", "abbreviated"), ("SEQUOIA EQUIPMENT REPAIR", "easy", "exact")],
     [("SEQUOIA HIGH SCHOOL", "service", "hard", "shared distinctive word"), ("SEQUOIA HOSPITAL", "retail", "hard", "shared distinctive word")]),
    ("Belmont Small Engine", "trade", "invented",
     [("BELMONT SMALL ENGINE", "easy", "exact"), ("BELMONT SM ENGINE", "hard", "abbreviated")],
     [("BELMONT IRON WORKS", "trade", "hard", "shared town name")]),
    ("Pacific Coast Pavers", "trade", "invented",
     [("PACIFIC COAST PAVERS", "easy", "exact"), ("PAC COAST PAVERS", "hard", "abbreviated")],
     [("PACIFIC COAST ROOFING", "trade", "hard", "shared words, related trade"), ("PACIFIC GAS & ELECTRIC", "utility", "hard", "shared word")]),
    ("Skyline Waste & Recycling", "utility", "invented",
     [("SKYLINE WASTE & RECYCL", "hard", "truncated"), ("SKYLINE WASTE", "easy", "short form")],
     [("SKYLINE COLLEGE BOOKSTORE", "retail", "hard", "shared distinctive word"), ("RECOLOGY SAN MATEO", "utility", "easy", "same trade, no shared word")]),
    ("Martinez Hauling", "trade", "invented",
     [("MARTINEZ HAULING", "easy", "exact"), ("MARTINEZ HAUL", "hard", "truncated")],
     [("MARTINEZ AUTO SALES", "trade", "hard", "shared surname"), ("JUNK KING HAULING", "trade", "hard", "same trade, shared word")]),
    ("Rosa's Taqueria", "restaurant", "invented",
     [("ROSAS TAQUERIA", "easy", "apostrophe dropped"), ("ROSAS TAQ", "hard", "truncated")],
     [("ROSAS FLOWER SHOP", "retail", "hard", "shared name"), ("TAQUERIA LA CUMBRE", "restaurant", "hard", "same trade, shared word")]),
    ("Delta Bark & Mulch", "trade", "invented",
     [("DELTA BARK & MULCH", "easy", "exact"), ("DELTA BARK MULCH", "easy", "& dropped")],
     [("DELTA AIR LINES", "retail", "hard", "shared distinctive word"), ("DELTA DENTAL OF CA", "insurer", "hard", "shared distinctive word")]),
    ("Lindgren Electric", "trade", "invented",
     [("LINDGREN ELECTRIC", "easy", "exact"), ("LINDGREN ELEC", "hard", "abbreviated")],
     [("GENERAL ELECTRIC SUPPLY", "trade", "hard", "same trade, shared word")]),
    ("Nguyen Concrete Pumping", "trade", "invented",
     [("NGUYEN CONCRETE PUMPING", "easy", "exact"), ("NGUYEN CONCRETE", "easy", "short form")],
     [("NGUYEN NAILS & SPA", "trade", "hard", "shared surname"), ("BAY CONCRETE PUMPING", "trade", "hard", "same trade, shared words")]),
    ("Atlas Portable Toilets", "service", "invented",
     [("ATLAS PORTABLE TOILETS", "easy", "exact"), ("ATLAS PORTABLE TOIL", "hard", "truncated")],
     [("ATLAS VAN LINES", "service", "hard", "shared distinctive word")]),
    ("Pacifica Uniform Supply", "service", "invented",
     [("PACIFICA UNIFORM SUPPLY", "easy", "exact"), ("PACIFICA UNIF SUP", "hard", "abbreviated")],
     [("PACIFICA BEACH HOTEL", "service", "hard", "shared distinctive word"), ("CINTAS UNIFORM", "service", "hard", "same trade, shared word")]),
    # ---- national chains as past payees ----
    ("Home Depot", "retail", "chain",
     [("THE HOME DEPOT #0627", "easy", "store number"), ("=HOMEDEPOT.COM 800-430-3376", "hard", "web store, squashed")],
     [("HOME GOODS #0412", "retail", "hard", "shared word"), ("=OFFICE DEPOT #2241", "retail", "hard", "shared word")]),
    ("Shell", "retail", "chain",
     [("SHELL OIL 57442 SAN MATEO", "easy", "store number, city"), ("SHELL SERVICE STATION", "easy", "suffix")],
     [("SHELLS SEAFOOD", "restaurant", "hard", "shared word")]),
    ("Costco", "retail", "chain",
     [("COSTCO WHSE #0144", "easy", "warehouse number"), ("COSTCO GAS #0144", "easy", "the gas station")],
     [("COST PLUS WORLD MKT", "retail", "hard", "prefix collision")]),
    ("Amazon", "online", "chain",
     [("=AMZN MKTP US*2K4LZ0P1", "hard", "marketplace code"), ("=AMAZON.COM*MK1AB2CD3", "easy", "with order code")],
     [("AMAZING GRASS LAWN CARE", "trade", "hard", "prefix collision")]),
    ("Lowe's", "retail", "chain",
     [("LOWES #01234", "easy", "store number"), ("LOWE'S HOME CENTERS", "easy", "full name")],
     [("LOWE ENTERPRISES", "service", "hard", "shared name")]),
    ("Starbucks", "restaurant", "chain",
     [("STARBUCKS STORE 05521", "easy", "store number"), ("=SQ *STARBUCKS RSV", "hard", "Square, reserve store")],
     [("STAR BUFFET", "restaurant", "hard", "prefix collision")]),
    ("AT&T", "utility", "chain",
     [("AT&T MOBILITY", "easy", "division"), ("=ATT*BILL PAYMENT 800-331-0500", "hard", "ampersand dropped")],
     [("ATTIC INSULATION PROS", "trade", "hard", "prefix collision")]),
    ("Verizon", "utility", "chain",
     [("VERIZON WIRELESS", "easy", "division"), ("=VZWRLSS*APOCC VISB", "hard", "Verizon's card descriptor")],
     [("HORIZON DISTRIBUTION", "trade", "hard", "rhyming name")]),
    ("Google", "online", "chain",
     [("=GOOGLE *ADS4471923", "easy", "ads"), ("=GOOGLE *GSUITE_CRAIGSD", "easy", "workspace")],
     [("GOOGIES DINER", "restaurant", "hard", "prefix collision")]),
]

# Pairs scored separately: a defensible answer either way. (past payee, description, direction, lean, note)
SAME_PAYEE_DEBATABLE = [
    ("Met Life Dental", "METLIFE ACH PREMIUM", "out", True, "MetLife is the parent; the dental plan is probably billed by it"),
    ("United States Treasury", "IRS USATAXPYMT", "out", True, "the IRS is a Treasury bureau, but a different payee name"),
    ("Fidelity", "FIDELITY NATL TITLE", "out", False, "past payee name is too generic to rule out"),
    ("Fidelity", "FIDELITY INVESTMENTS ACH", "out", True, "the generic name fits; can't tell which Fidelity the books meant"),
    ("Tony Rondonuwu", "RONDONUWU FRUIT AND VEGI", "in", False, "shared surname; may be the same owner"),
    ("Computers by Jenni", "JENNIS COMPUTER SERVICE", "out", True, "same name and trade, different wording"),
    ("Hall Properties", "CHECK 1052", "out", False, "no payee in the description at all"),
    ("Shara Barnett", "DEPOSIT BARNETT DESIGN", "in", False, "a customer person and a customer business that share a surname; may be her company"),
    ("Barnett Design", "ZELLE FROM SHARA BARNETT", "in", False, "the business's owner may be paying it personally"),
    ("Kate Whelan", "ZELLE FROM KATHERINE WHELAN", "in", True, "Kate is short for Katherine, but not certainly the same person"),
    ("Amazon", "AWS EMEA AWS.AMAZON.CO", "out", True, "Amazon Web Services is an Amazon company, billed separately"),
    ("Starbucks", "STARBUCKS CARD RELOAD", "out", True, "same company, but a prepaid reload rather than a purchase"),
    ("Google", "GOOGLE *YOUTUBE PREMIUM", "out", True, "same company; a personal subscription"),
    ("Costco", "COSTCO TRAVEL", "out", True, "Costco's travel agency, billed by Costco"),
    ("Home Depot", "HOME DEPOT CREDIT SVCS ONLINE PMT", "out", False, "a payment on the Home Depot store card, run by a bank"),
    ("Shell", "SHELL RECHARGE EV", "out", True, "Shell's EV charging network"),
    ("Chin's Gas and Oil", "CHINS AUTO SERVICE", "out", False, "same surname and an adjacent trade; could be the same family business"),
    ("Hicks Hardware", "HICKS LUMBER", "out", False, "same surname, overlapping trade; could be a second store"),
    ("Tania's Nursery", "TANIAS GARDEN CENTER", "out", True, "same name, same trade, different wording"),
    ("Lee Advertising", "LEE MARKETING GROUP", "out", False, "same surname, adjacent trade"),
    ("EDD", "EMPLOYMENT DEVELOPMENT DEPT UI", "out", True, "the EDD, but for unemployment insurance rather than payroll tax"),
    ("Cigna Health Care", "CIGNA DENTAL ACH", "out", True, "a Cigna product, possibly a different policy"),
    ("Peninsula Irrigation Supply", "PENINSULA IRRIGATION SVCS", "out", False, "supply store or a service company of the same name"),
    ("Cal Telephone", "CAL TEL & DATA", "out", True, "plausibly the same company's new name"),
]

# --- voucher_match ---------------------------------------------------------------------------------------
# The engine's voucher remarks, as the migrator writes them (src/eat/migrate/mapping/transactions.py) and as
# ERPNext writes a Payment Entry's.
EXPENSE_FOR = {"restaurant": "Meals and Entertainment", "retail": "Supplies", "trade": "Job Materials (Job Expenses) (Other)",
               "utility": "Utilities", "service": "Legal & Professional Fees", "insurer": "Insurance", "gov": "Payroll Payable",
               "person": "Cost of Labor", "online": "Office Expenses"}
VOUCHER_OVERRIDES = {"Chin's Gas and Oil": "Fuel", "PG&E": "Gas and Electric", "Cal Telephone": "Telephone", "Hall Properties": "Rent or Lease",
                     "Tania's Nursery": "Plants and Soil (Job Expenses:Job Materials)", "Squeaky Kleen Car Wash": "Automobile (Other)",
                     "Diego's Road Warrior Bodyshop": "Automobile (Other)", "Lee Advertising": "Advertising", "Books by Bessie": "Bookkeeper",
                     "Robertson & Associates": "Accounting", "United States Treasury": "Payroll Payable", "Shell": "Fuel", "Costco": "Supplies",
                     "Google": "Advertising", "Verizon": "Telephone", "AT&T": "Telephone", "Home Depot": "Job Materials (Job Expenses) (Other)"}

# Extra voucher_match cases that aren't party-name pairs. Every voucher is in the bank line's direction: ERPNext
# only offers a deposit a receipt and a withdrawal a payment, so an opposite-direction voucher never reaches the model.
# (description, direction, voucher spec, label, difficulty, note)
# voucher spec: ("pe", "Pay"|"Receive", party, ref) or ("je", remark, [accounts]).
VOUCHER_EXTRA = [
    ("MASTERCARD AUTOPAY", "out", ("je", "QBO CreditCard 139: Monthly Payment", ["Mastercard", "Checking"]), True, "easy", "card payment journal"),
    ("PAYMENT TO MASTERCARD ENDING 8812", "out", ("je", "QBO CreditCard 139: Monthly Payment", ["Mastercard", "Checking"]), True, "easy", "card payment journal"),
    ("VISA ONLINE PAYMENT", "out", ("je", "QBO CreditCard 160: Monthly Payment", ["Visa", "Checking"]), True, "easy", "card payment journal"),
    ("MASTERCARD AUTOPAY", "out", ("je", "QBO CreditCard 160: Monthly Payment", ["Visa", "Checking"]), False, "hard", "the other card"),
    ("VISA ONLINE PAYMENT", "out", ("je", "QBO CreditCard 139: Monthly Payment", ["Mastercard", "Checking"]), False, "hard", "the other card"),
    ("ONLINE TRANSFER TO SAVINGS XXXX441", "out", ("je", "QBO Transfer 212", ["Checking", "Savings"]), True, "easy", "transfer journal"),
    ("ONLINE TRANSFER FROM SAVINGS XXXX441", "in", ("je", "QBO Transfer 214", ["Savings", "Checking"]), True, "easy", "transfer journal"),
    ("ONLINE TRANSFER TO SAVINGS XXXX441", "out", ("je", "QBO CreditCard 139: Monthly Payment", ["Mastercard", "Checking"]), False, "hard", "card payment, not a transfer"),
    ("GUSTO PAYROLL TRANSFER NET PAY", "out", ("je", "QBO Transfer 212", ["Checking", "Savings"]), False, "hard", "payroll, not an own-account transfer"),
    ("MASTERCARD AUTOPAY", "out", ("je", "QBO Transfer 212", ["Checking", "Savings"]), False, "hard", "a card payment against a transfer journal"),
    ("CHECK 1047 BOOKS BY BESSIE", "out", ("je", "QBO Check 1047 Books by Bessie", ["Checking", "Bookkeeper"]), True, "easy", "check with payee"),
    ("CHECK 1075 TIM PHILIP", "out", ("je", "QBO Check 1075 Tim Philip Masonry", ["Checking", "Cost of Labor"]), True, "hard", "check, payee truncated"),
    ("CHECK 1080 PAM SEITZ", "out", ("je", "QBO Check 1080 Hicks Hardware", ["Checking", "Supplies"]), False, "easy", "check names a different payee"),
    ("ACH CREDIT FREEMAN SPORTING GDS", "in", ("pe", "Receive", "Freeman Sporting Goods:0969 Ocean View Road", "4112"), True, "hard", "sub-customer"),
    ("ACH CREDIT FREEMAN SPORTING GDS", "in", ("pe", "Receive", "Freeman Sporting Goods:55 Twin Lane", "4113"), True, "hard", "the other sub-customer"),
    ("ACH CREDIT FREEMAN AUTO BODY", "in", ("pe", "Receive", "Freeman Sporting Goods:55 Twin Lane", "4113"), False, "hard", "shared name, sub-customer"),
    ("ZELLE FROM DYLAN SOLLFRANK", "in", ("je", "QBO SalesReceipt 1011 Dylan Sollfrank", ["Checking", "Services"]), True, "easy", "sales receipt"),
    ("ZELLE FROM KATE WHELAN", "in", ("je", "QBO SalesReceipt 1011 Dylan Sollfrank", ["Checking", "Services"]), False, "easy", "different customer"),
    ("REMOTE DEPOSIT RED ROCK DINER", "in", ("je", "QBO Deposit 1404: Red Rock Diner", ["Checking", "Undeposited Funds"]), True, "easy", "deposit journal with note"),
    ("REMOTE DEPOSIT RED ROCK DINER", "in", ("je", "QBO Deposit 1405: Red Robin catering", ["Checking", "Undeposited Funds"]), False, "hard", "deposit note names a different customer"),
    ("SQ *BOBS BURGER JOINT", "out", ("je", "QBO Cash 151 Bob's Burger Joint: Bought lunch for crew", ["Checking", "Meals and Entertainment"]), True, "easy", "cash purchase with memo"),
    ("BOBS DISCOUNT FURNITURE", "out", ("je", "QBO Cash 151 Bob's Burger Joint: Bought lunch for crew", ["Checking", "Meals and Entertainment"]), False, "hard", "shared first word"),
    ("ONLINE BILL PAY NORTON LUMBER", "out", ("pe", "Pay", "Norton Lumber and Building Materials", "QBO BillPayment 7"), True, "easy", "bill payment"),
    ("ONLINE BILL PAY NORTON LUMBER", "out", ("je", "QBO Bill Payment 7", ["Checking", "Accounts Payable (A/P)"]), True, "hard", "bill payment journal with no party in the remark"),
    ("EDD DE 88 PAYMENT ACH", "out", ("je", "QBO Check 201 EDD", ["Checking", "Payroll Payable"]), True, "easy", "payroll tax"),
    ("EDDIE BAUER #0312", "out", ("je", "QBO Check 201 EDD", ["Checking", "Payroll Payable"]), False, "hard", "prefix collision"),
    ("US TREASURY 220 EFTPS", "out", ("je", "QBO Check 202 EDD", ["Checking", "Payroll Payable"]), False, "hard", "both payroll tax agencies"),
    ("EDD EFTPMT", "out", ("je", "QBO Check 202 United States Treasury", ["Checking", "Payroll Payable"]), False, "hard", "both payroll tax agencies"),
]

VOUCHER_DEBATABLE = [
    ("CHECK 1052", "out", ("pe", "Pay", "Hall Properties", "11"), False, "no party in the description; only the reference can decide"),
    ("CHECK 1052", "out", ("je", "QBO CreditCard 139: Monthly Payment", ["Mastercard", "Checking"]), False, "a card can be paid by check"),
    ("DEPOSIT", "in", ("pe", "Receive", "Amy's Bird Sanctuary", "1021"), False, "bare deposit, nothing to compare"),
    ("METLIFE ACH PREMIUM", "out", ("pe", "Pay", "Met Life Dental", "16"), True, "parent company name"),
    ("SQ *TANIA'S NURSERY", "out", ("je", "QBO CreditCard 117 Tania's Nursery", ["Mastercard", "Plants and Soil (Job Expenses:Job Materials)"]), False,
     "same party, but the voucher was paid by credit card, not from this bank account"),
    ("IRS USATAXPYMT", "out", ("je", "QBO Check 202 United States Treasury", ["Checking", "Payroll Payable"]), True, "the IRS is a Treasury bureau"),
    ("DEPOSIT BARNETT DESIGN", "in", ("pe", "Receive", "Shara Barnett", "1190"), False, "may be her company paying her invoice"),
    ("ZELLE FROM KATHERINE WHELAN", "in", ("pe", "Receive", "Kate Whelan", "1201"), True, "Kate is short for Katherine"),
    ("REMOTE DEPOSIT", "in", ("je", "QBO Deposit 1404", ["Checking", "Undeposited Funds"]), True, "bare deposit against a bare deposit journal"),
    ("ONLINE TRANSFER REF #IBQ2X7", "out", ("je", "QBO Transfer 212", ["Checking", "Savings"]), True, "a transfer, but the destination isn't named"),
    ("AMAZON WEB SERVICES", "out", ("je", "QBO CreditCard 188 Amazon", ["Visa", "Office Expenses"]), False, "Amazon company, but a card voucher"),
    ("FIDELITY NATL TITLE", "out", ("pe", "Pay", "Fidelity", "31"), False, "the party's name is too generic to rule out"),
    ("RONDONUWU FRUIT AND VEGI", "in", ("pe", "Receive", "Tony Rondonuwu", "1033"), False, "shared surname; may be the same owner"),
    ("CHINS AUTO SERVICE", "out", ("je", "QBO Cash 132 Chin's Gas and Oil", ["Checking", "Fuel"]), False, "same surname, adjacent trade"),
    ("JENNIS COMPUTER SERVICE", "out", ("pe", "Pay", "Computers by Jenni", "14"), True, "same name and trade, different wording"),
]

# --- is_transfer -----------------------------------------------------------------------------------------
# Three companies' complete account lists. A is the sandbox chart as migrated (Checking, Savings,
# Mastercard, Visa), with plausible banks and issuers added; B and C are variants with other banks and
# cards, so the same description can be a transfer for one company and not for another.
PROFILES = {
    "A": {"accounts": ["Checking: Wells Fargo business checking", "Savings: Wells Fargo business savings",
                       "Mastercard: Capital One Spark business Mastercard", "Visa: Chase Ink business Visa"],
          "bank": "WELLS FARGO", "cards": {"CAPITAL ONE": "MASTERCARD", "CHASE": "VISA"}, "other": set()},
    "B": {"accounts": ["Checking: Chase business checking", "Savings: Chase business savings",
                       "Mastercard: Citi business Mastercard", "Visa: U.S. Bank business Visa",
                       "American Express: Amex Blue Business Plus card", "PayPal: PayPal business balance"],
          "bank": "CHASE", "cards": {"CITI": "MASTERCARD", "US BANK": "VISA", "AMEX": "AMEX"}, "other": {"PAYPAL"}},
    "C": {"accounts": ["Checking: Bank of America business checking", "Savings: Bank of America business savings",
                       "Money Market: Charles Schwab business money market", "Visa: Bank of America business Visa",
                       "Discover: Discover it Business card"],
          "bank": "BOFA", "cards": {"BOFA": "VISA", "DISCOVER": "DISCOVER"}, "other": {"SCHWAB"}},
}


def transfer_label(target, profile):
    """The rule, as the question states it: yes only when the other side is one of the company's own listed
    accounts. A card or account not on the list is not a transfer.
    target: "own" (savings/checking at the company's bank), "card:<ISSUER>", "net:<NETWORK>",
    "card:<ISSUER>/<NETWORK>", "other:<NAME>" (PayPal, Schwab), or "none" (not a transfer anywhere)."""
    p = PROFILES[profile]
    if target == "own":
        return True
    if target == "none":
        return False
    kind, what = target.split(":")
    if kind == "card":
        issuer, _, network = what.partition("/")
        return issuer in p["cards"] and (not network or p["cards"][issuer] == network)
    if kind == "net":
        return what in p["cards"].values()
    if kind == "other":
        return what in p["other"]
    raise ValueError(target)


# (description, direction, line's account, target, profiles, difficulty, note)
# profiles: which companies' feeds this line can appear in. A bank's own transfer wording only appears in
# that bank's feed; a card issuer's ACH name can appear in any.
IS_TRANSFER = [
    # own transfers, in each bank's wording
    ("ONLINE TRANSFER TO BUSINESS SAVINGS XXXXXX1104 REF #IBEQRZ4G9J", "out", "Checking", "own", "A", "easy", "Wells Fargo to savings"),
    ("ONLINE TRANSFER FROM BUSINESS SAVINGS XXXXXX1104 REF #IB0X3BQK7T", "in", "Checking", "own", "A", "easy", "Wells Fargo from savings"),
    ("OVERDRAFT PROTECTION FROM SAVINGS XXXXXX1104", "in", "Checking", "own", "A", "easy", "overdraft sweep"),
    ("WF MOBILE TRANSFER TO SAVINGS XXXXXX1104", "out", "Checking", "own", "A", "easy", "mobile"),
    ("RECURRING TRANSFER TO BUSINESS SAVINGS REF #OPE88KQ2", "out", "Checking", "own", "A", "easy", "scheduled"),
    ("ONLINE TRANSFER FROM BUSINESS CHECKING XXXXXX7789 REF #IB9QX2LM4P", "in", "Savings", "own", "A", "easy", "the savings side"),
    ("Online Transfer to SAV ...1104 transaction#: 18823450012", "out", "Checking", "own", "B", "easy", "Chase to savings"),
    ("Online Transfer from SAV ...1104 transaction#: 18823459931", "in", "Checking", "own", "B", "easy", "Chase from savings"),
    ("Online Transfer from CHK ...7789 transaction#: 18823461120", "in", "Savings", "own", "B", "easy", "the savings side"),
    ("ONLINE REALTIME TRANSFER TO SAV XXXX1104", "out", "Checking", "own", "B", "hard", "realtime wording"),
    ("Online Banking transfer to SAV 1104 Confirmation# 3J8KX2PQ7", "out", "Checking", "own", "C", "easy", "BofA to savings"),
    ("Online Banking transfer from SAV 1104 Confirmation# 4K2LQ9RX1", "in", "Checking", "own", "C", "easy", "BofA from savings"),
    ("Online Banking transfer from CHK 7789 Confirmation# 5M1PZ8TQ4", "in", "Savings", "own", "C", "easy", "the savings side"),
    ("BKOFAMERICA MOBILE 11/02 TRANSFER TO SAV 1104", "out", "Checking", "own", "C", "hard", "BofA mobile, squashed bank name"),
    ("INTERNAL TRANSFER TO SAVINGS", "out", "Checking", "own", "ABC", "easy", "generic"),
    ("XFER TO SAVINGS 1104 ONLINE", "out", "Checking", "own", "ABC", "hard", "XFER"),
    ("TRANSFER FROM SAVINGS TO CHECKING REF 2231", "in", "Checking", "own", "ABC", "easy", "explicit"),
    ("TFR FROM SAV ACCT", "in", "Checking", "own", "ABC", "hard", "TFR, abbreviated"),
    ("SWEEP TO SAVINGS", "out", "Checking", "own", "AB", "hard", "sweep"),
    ("BOOK TRANSFER CREDIT FROM SAV", "in", "Checking", "own", "AB", "hard", "book transfer"),
    ("ONLINE TRANSFER TO SAVINGS", "out", "Checking", "own", "ABC", "easy", "generic"),
    ("MOBILE TRANSFER TO SAVINGS", "out", "Checking", "own", "ABC", "easy", "mobile"),
    ("TRANSFER TO SAVINGS ACCT ENDING 1104", "out", "Checking", "own", "ABC", "easy", "account ending"),
    ("AUTOMATIC TRANSFER FROM SAVINGS", "in", "Checking", "own", "ABC", "easy", "automatic"),
    ("CAPITAL ONE ONLINE PYMT", "out", "Checking", "card:CAPITAL ONE", "ABC", "easy", "issuer"),
    ("CHASE CARD SERVICES PMT", "out", "Checking", "card:CHASE", "ABC", "easy", "issuer"),
    ("AMEX AUTOPAY PAYMENT", "out", "Checking", "card:AMEX", "ABC", "easy", "issuer"),
    ("DISCOVER CARD AUTOPAY", "out", "Checking", "card:DISCOVER", "ABC", "easy", "issuer"),
    # card payments: issuer ACH names, network names, and issuer plus network
    ("CAPITAL ONE CRCARDPMT", "out", "Checking", "card:CAPITAL ONE", "ABC", "hard", "squashed"),
    ("CAPITAL ONE MOBILE PMT", "out", "Checking", "card:CAPITAL ONE", "ABC", "easy", "issuer"),
    ("CAPITAL ONE DES:CRCARDPMT ID:XXXXX88211 INDN:CRAIGS DESIGN AND LA CO ID:XXXXX97350 WEB", "out", "Checking", "card:CAPITAL ONE", "C", "hard", "BofA's ACH detail format"),
    ("CHASE CREDIT CRD AUTOPAY PPD ID: 4760039224", "out", "Checking", "card:CHASE", "ABC", "easy", "issuer"),
    ("CHASE CREDIT CRD EPAY", "out", "Checking", "card:CHASE", "ABC", "hard", "issuer, abbreviated"),
    ("CITI CARD ONLINE PAYMENT", "out", "Checking", "card:CITI", "ABC", "easy", "issuer"),
    ("CITI AUTOPAY PAYMENT", "out", "Checking", "card:CITI", "ABC", "easy", "issuer"),
    ("US BANK CREDIT CARD PAYMENT", "out", "Checking", "card:US BANK", "ABC", "easy", "issuer"),
    ("U.S. BANK CARD PMT ONLINE", "out", "Checking", "card:US BANK", "ABC", "hard", "issuer, punctuation"),
    ("AMEX EPAYMENT ACH PMT", "out", "Checking", "card:AMEX", "ABC", "easy", "issuer"),
    ("AMERICAN EXPRESS ACH PMT", "out", "Checking", "card:AMEX", "ABC", "easy", "issuer"),
    ("DISCOVER E-PAYMENT", "out", "Checking", "card:DISCOVER", "ABC", "easy", "issuer"),
    ("DISCOVER DES:E-PAYMENT ID:XXXXX4410 INDN:CRAIGS DESIGN AND LA", "out", "Checking", "card:DISCOVER", "C", "hard", "BofA's ACH detail format"),
    ("BANK OF AMERICA CREDIT CARD BILL PAYMENT", "out", "Checking", "card:BOFA", "ABC", "easy", "issuer"),
    ("BK OF AMER VISA ONLINE PMT", "out", "Checking", "card:BOFA/VISA", "ABC", "hard", "issuer and network; a Visa from another issuer is not this card"),
    ("ONLINE BANKING PAYMENT TO CRD 4412 CONFIRMATION# 7QK2MX", "out", "Checking", "card:BOFA", "C", "hard", "BofA paying its own card, card unnamed"),
    ("WELLS FARGO CARD ONLINE PMT", "out", "Checking", "card:WELLS FARGO", "ABC", "hard", "the checking bank's card; nobody holds one"),
    ("BARCLAYCARD US CREDITCARD PAYMENT", "out", "Checking", "card:BARCLAYS", "ABC", "easy", "issuer not on any list"),
    ("SYNCHRONY BANK PAYMENT", "out", "Checking", "card:SYNCHRONY", "ABC", "hard", "store-card issuer, not on any list"),
    ("MASTERCARD AUTOPAY PAYMENT", "out", "Checking", "net:MASTERCARD", "ABC", "easy", "network only"),
    ("PAYMENT TO MASTERCARD ENDING 8812", "out", "Checking", "net:MASTERCARD", "ABC", "easy", "network only"),
    ("CREDIT CARD PAYMENT MC", "out", "Checking", "net:MASTERCARD", "ABC", "hard", "MC for Mastercard"),
    ("VISA ONLINE PAYMENT", "out", "Checking", "net:VISA", "ABC", "easy", "network only"),
    ("ONLINE PAYMENT TO VISA XXXX2201", "out", "Checking", "net:VISA", "ABC", "easy", "network only"),
    # other own accounts: PayPal, Schwab
    ("PAYPAL TRANSFER PPD ID: PAYPALSI77", "in", "Checking", "other:PAYPAL", "ABC", "hard", "from a PayPal balance"),
    ("PAYPAL INST XFER", "out", "Checking", "other:PAYPAL", "ABC", "hard", "to a PayPal balance"),
    ("CAPITAL ONE CASH ADVANCE", "in", "Checking", "card:CAPITAL ONE", "AB", "hard", "money in from a card: a transfer only if the card is the company's"),
    ("SCHWAB MONEYLINK TRANSFER", "out", "Checking", "other:SCHWAB", "ABC", "hard", "to a Schwab account"),
    ("CHARLES SCHWAB DES:MONEYLINK ID:XXXXX4410", "in", "Checking", "other:SCHWAB", "C", "hard", "from a Schwab account, BofA format"),
    # not transfers anywhere: look-alikes
    ("CAPITAL ONE AUTO LOAN PMT", "out", "Checking", "none", "ABC", "hard", "card issuer's name, but a loan"),
    ("CHASE MORTGAGE PAYMENT", "out", "Checking", "none", "ABC", "hard", "issuer's name, but a mortgage"),
    ("DISCOVER STUDENT LOANS", "out", "Checking", "none", "ABC", "hard", "card issuer's name, but a loan"),
    ("AMEX SETTLEMENT DEPOSIT", "in", "Checking", "none", "B", "hard", "card-sales settlement from Amex, not a card account"),
    ("CITI MERCHANT SVCS FEE", "out", "Checking", "none", "B", "hard", "card issuer's name, but a merchant fee"),
    ("ONLINE TRANSFER TO WEISKOPF CONSULTING REF #IBK2Q8MX4T", "out", "Checking", "none", "A", "hard", "own-transfer wording, but to another party"),
    ("Online Transfer to PAM SEITZ transaction#: 18823477781", "out", "Checking", "none", "B", "hard", "own-transfer wording, but to a person"),
    ("Online Banking transfer to CHK 3391 for TIM PHILIP Confirmation# 6Q2KX9", "out", "Checking", "none", "C", "hard", "own-transfer wording, but to a vendor"),
    ("WIRE TRANSFER TO HALL PROPERTIES", "out", "Checking", "none", "ABC", "easy", "wire to a vendor"),
    ("ZELLE PAYMENT TO TIM PHILIP", "out", "Checking", "none", "ABC", "easy", "Zelle to a vendor"),
    ("VENMO PAYMENT 1023881", "out", "Checking", "none", "AB", "easy", "person-to-person payment"),
    ("POS PURCHASE VISA DEBIT HICKS HARDWARE", "out", "Checking", "none", "ABC", "hard", "VISA in a purchase"),
    ("MASTERCARD MERCHANT SETTLEMENT FEE", "out", "Checking", "none", "AB", "hard", "merchant fee"),
    ("VISA DEBIT PURCHASE CHINS GAS AND OIL", "out", "Checking", "none", "AC", "hard", "VISA in a purchase"),
    ("GUSTO PAYROLL TRANSFER NET PAY", "out", "Checking", "none", "ABC", "hard", "payroll"),
    ("ACH TRANSFER EDD DE 88", "out", "Checking", "none", "ABC", "hard", "tax payment with TRANSFER"),
    ("US TREASURY 220 EFTPS", "out", "Checking", "none", "AB", "easy", "tax payment"),
    ("MONTHLY SERVICE FEE", "out", "Checking", "none", "ABC", "easy", "bank fee"),
    ("WIRE TRANSFER FEE", "out", "Checking", "none", "ABC", "hard", "fee with TRANSFER"),
    ("ONLINE TRANSFER FEE", "out", "Checking", "none", "AB", "hard", "fee with TRANSFER"),
    ("INTEREST PAYMENT", "in", "Savings", "none", "ABC", "easy", "interest"),
    ("SBA LOAN PAYMENT 0042", "out", "Checking", "none", "ABC", "easy", "loan payment to a lender"),
    ("KUBOTA CREDIT CORP PMT", "out", "Checking", "none", "AC", "hard", "equipment loan"),
    ("DEPOSIT COOL CARS", "in", "Checking", "none", "ABC", "easy", "customer deposit"),
    ("ZELLE FROM JOHN MELTON", "in", "Checking", "none", "AB", "easy", "customer payment"),
    ("INCOMING WIRE FROM FREEMAN SPORTING GOODS", "in", "Checking", "none", "AC", "easy", "customer wire"),
    ("CHECK 1052", "out", "Checking", "none", "ABC", "easy", "check, no sign of a transfer"),
    ("SHELL OIL 57442 SAN MATEO", "out", "Checking", "none", "AB", "easy", "purchase"),
    ("PG&E WEB ONLINE BILL PAY", "out", "Checking", "none", "AC", "easy", "bill pay"),
    ("ONLINE BILL PAY TO CAL TELEPHONE", "out", "Checking", "none", "ABC", "hard", "ONLINE and PAY"),
    ("REFUND FROM HICKS HARDWARE", "in", "Checking", "none", "AB", "easy", "vendor refund"),
    ("ACH DEBIT INSURANCE BROSNAHAN", "out", "Checking", "none", "AC", "easy", "insurance"),
    ("WISE INC TRANSFER TO NORTON LUMBER", "out", "Checking", "none", "ABC", "hard", "money transfer service paying a vendor"),
    ("RETURNED ITEM CHARGEBACK", "out", "Checking", "none", "AB", "easy", "returned deposit"),
    ("TRANSFER TO OWNER PERSONAL CHK", "out", "Checking", "none", "ABC", "hard", "the owner's personal account is not a company account"),
    ("ATM WITHDRAWAL 1123 SAN MATEO", "out", "Checking", "none", "ABC", "hard", "cash; no cash account on the list"),
    ("CASH DEPOSIT AT BRANCH", "in", "Checking", "none", "AB", "hard", "cash takings; no cash account on the list"),
    ("STRIPE TRANSFER ST-X8Y2", "in", "Checking", "none", "ABC", "hard", "card-sales payout; Stripe is not on the list"),
    ("SQUARE INC DEPOSIT 231104", "in", "Checking", "none", "ABC", "hard", "card-sales payout; Square is not on the list"),
    ("INTUIT PAYMENTS DEPOSIT", "in", "Checking", "none", "AC", "hard", "card-sales payout"),
    ("AMAZON.COM*MK1AB2CD3", "out", "Checking", "none", "AB", "easy", "purchase"),
    ("HOME DEPOT CREDIT SVCS ONLINE PMT", "out", "Checking", "card:HOME DEPOT", "ABC", "hard", "a store card not on any list"),
]

IS_TRANSFER_DEBATABLE = [
    ("ONLINE TRANSFER REF #IBQ2X7", "out", "Checking", "A", False, "a transfer, but the destination isn't named"),
    ("TRANSFER TO XXXXXX9921", "out", "Checking", "B", False, "masked account number; can't tell whose"),
    ("CREDIT CARD AUTOPAY", "out", "Checking", "A", True, "a card payment that names no card; the company has two"),
    ("E-PAYMENT", "out", "Checking", "C", True, "bare e-payment; card payments usually read this way"),
    ("CARDMEMBER SERV WEB PYMT", "out", "Checking", "B", True, "Cardmember Service bills for U.S. Bank cards, among others"),
    ("ELAN FINANCIAL SVC PMT", "out", "Checking", "B", True, "Elan issues U.S. Bank business cards, among others"),
    ("LOAN ADVANCE FROM LINE OF CREDIT", "in", "Checking", "A", False, "the company's own credit line, but not on the list"),
    ("CREDIT CARD PAYMENT", "out", "Checking", "C", True, "names no card; the company has two"),
    ("PAYMENT THANK YOU", "out", "Checking", "B", True, "issuer wording that names no issuer"),
]

# --- account_for_new_payee -------------------------------------------------------------------------------
JM = "Job Materials (Job Expenses) (Other)"
PS = "Plants and Soil (Job Expenses:Job Materials)"
SD = "Sprinklers and Drip Systems (Job Expenses:Job Materials)"
DP = "Decks and Patios (Job Expenses:Job Materials)"
# (description, label, difficulty, note). Easy: the description says what kind of business it is, or names a
# brand nearly everyone knows for one thing. Hard: it doesn't, or it carries misleading words.
ACCOUNT = [
    # Fuel
    ("SHELL OIL 57442 SAN MATEO CA", "Fuel", "easy", "gas station"), ("CHEVRON 0091234 REDWOOD CITY", "Fuel", "easy", "gas station"),
    ("ARCO #82231 AMPM", "Fuel", "easy", "gas station with store"), ("VALERO 4412 BELMONT", "Fuel", "easy", "gas station"),
    ("COSTCO GAS #0144", "Fuel", "easy", "warehouse gas"), ("76 - SAN CARLOS 0123", "Fuel", "hard", "brand is a number"),
    ("ROTTEN ROBBIE #42", "Fuel", "hard", "regional gas chain"), ("PACIFIC PRIDE CARDLOCK 0088", "Fuel", "hard", "commercial fueling"),
    ("SPEEDWAY 03321", "Fuel", "easy", "gas station"), ("UNION 76 HALF MOON BAY", "Fuel", "easy", "gas station"),
    # Telephone
    ("AT&T MOBILITY ONLINE PMT", "Telephone", "easy", "mobile phone"), ("VERIZON WRLS AUTOPAY", "Telephone", "easy", "mobile phone"),
    ("VZWRLSS*APOCC VISB", "Telephone", "hard", "Verizon's card descriptor"), ("T-MOBILE AUTO PAY", "Telephone", "easy", "mobile phone"),
    ("RINGCENTRAL INC", "Telephone", "hard", "business phone service"), ("GOOGLE *VOICE", "Telephone", "hard", "phone service from Google"),
    # Advertising
    ("GOOGLE *ADS4471923", "Advertising", "easy", "search ads"), ("FACEBK *ADS 8XK2", "Advertising", "easy", "social ads"),
    ("YELP ADVERTISING", "Advertising", "easy", "listing ads"), ("NEXTDOOR ADS", "Advertising", "easy", "local ads"),
    ("VALPAK OF SAN MATEO", "Advertising", "hard", "direct-mail coupons"), ("SAN MATEO DAILY JOURNAL AD", "Advertising", "easy", "newspaper ad"),
    ("CLEAR CHANNEL OUTDOOR", "Advertising", "hard", "billboards"), ("MSFT * BING ADS", "Advertising", "easy", "search ads"),
    ("LINKEDIN *ADS 4K2", "Advertising", "easy", "social ads"), ("PAYPAL *LOCALIQ", "Advertising", "hard", "ad agency through PayPal"),
    # Travel
    ("UNITED AIRLINES 0162345", "Travel", "easy", "airfare"), ("MARRIOTT SAN DIEGO", "Travel", "easy", "hotel"),
    ("UBER *TRIP HELP.UBER.COM", "Travel", "easy", "ride"), ("SOUTHWES 5262145533312", "Travel", "hard", "airline, truncated"),
    ("LYFT *RIDE TUE 8AM", "Travel", "easy", "ride"), ("HAMPTON INN FRESNO", "Travel", "easy", "hotel"),
    ("EXPEDIA 7239934", "Travel", "hard", "travel agency"), ("CLIPPER CARD CALTRAIN", "Travel", "hard", "transit fare"),
    ("ALASKA AIR 0272156", "Travel", "easy", "airfare"), ("HILTON GARDEN INN SACRAMENTO", "Travel", "easy", "hotel"),
    ("AMTRAK .COM 2270411", "Travel", "easy", "train fare"),
    # Meals and Entertainment
    ("DOORDASH*CREW LUNCH", "Meals and Entertainment", "easy", "crew meal"), ("TST* HAPPY DONUTS SAN MATEO", "Meals and Entertainment", "easy", "local food"),
    ("PANERA BREAD #4412 SAN MATEO", "Meals and Entertainment", "easy", "local restaurant"), ("CHIPOTLE 1882 SAN MATEO", "Meals and Entertainment", "easy", "local restaurant"),
    ("SQ *SAN MATEO BAGELS", "Meals and Entertainment", "easy", "local food"), ("TST* SUSHI SAMBA BURLINGAME", "Meals and Entertainment", "easy", "local restaurant"),
    ("UBER *EATS 8005928996", "Meals and Entertainment", "hard", "food delivery from a ride company"), ("GRUBHUB*TAQUERIA", "Meals and Entertainment", "easy", "food delivery"),
    # Insurance
    ("STATE FARM INSURANCE PREM", "Insurance (Other)", "easy", "business insurance"), ("NEXT INSURANCE US", "Insurance (Other)", "easy", "small-business insurer"),
    ("HISCOX INC", "Insurance (Other)", "hard", "insurer, no category word"), ("PROGRESSIVE COMMERCIAL AUTO INS", "Insurance (Other)", "easy", "commercial auto insurance"),
    ("THE HARTFORD BUS INS", "Insurance (Other)", "easy", "business insurance"),
    # Workers Compensation
    ("STATE COMP INS FUND", "Workers Compensation", "hard", "California's workers' comp insurer"), ("PIE INSURANCE WORKERS COMP", "Workers Compensation", "easy", "workers' comp"),
    ("ICW GROUP WC POLICY", "Workers Compensation", "hard", "WC abbreviation"),
    # Permits
    ("CITY OF SAN MATEO BLDG PERMIT", "Permits", "easy", "permit"), ("SAN MATEO COUNTY ENCROACHMENT PERMIT", "Permits", "easy", "permit"),
    ("CITY OF BURLINGAME PERMIT CTR", "Permits", "easy", "permit"), ("TOWN OF HILLSBOROUGH PERMITS", "Permits", "easy", "permit"),
    ("CITY OF MENLO PARK TREE REMOVAL PERMIT", "Permits", "easy", "permit"), ("COUNTY OF SAN MATEO PLANNING & BLDG", "Permits", "hard", "planning department, no permit word"),
    ("CITY OF PALO ALTO DEVELOPMENT SVCS", "Permits", "hard", "development services department"), ("TOWN OF ATHERTON BLDG DEPT", "Permits", "hard", "building department"),
    # Disposal Fees
    ("RECOLOGY SAN MATEO COUNTY", "Disposal Fees", "hard", "waste hauler"), ("SAN CARLOS TRANSFER STATION DUMP FEE", "Disposal Fees", "hard", "dump fee, TRANSFER in the name"),
    ("SHOREWAY ENVIRONMENTAL CTR", "Disposal Fees", "hard", "transfer station"), ("REPUBLIC SERVICES #0912", "Disposal Fees", "hard", "waste hauler"),
    ("WM EZPAY", "Disposal Fees", "hard", "waste hauler's autopay"), ("GREEN WASTE RECOVERY YARD WASTE", "Disposal Fees", "easy", "yard waste"),
    ("OX MOUNTAIN LANDFILL", "Disposal Fees", "easy", "landfill"),
    # Postal Expenses
    ("USPS PO 0571230404", "Postal Expenses", "easy", "post office"), ("USPS.COM CLICKNSHIP", "Postal Expenses", "easy", "postage"),
    ("STAMPS.COM", "Postal Expenses", "easy", "postage"), ("PITNEY BOWES POSTAGE", "Postal Expenses", "easy", "postage"),
    ("USPS STAMPS ENDICIA", "Postal Expenses", "hard", "postage reseller"),
    # Taxes & Licenses
    ("SAN MATEO CNTY TAX COLLECTOR BUS LIC", "Taxes & Licenses", "easy", "business license"), ("CA SECRETARY OF STATE FILING FEE", "Taxes & Licenses", "easy", "state filing fee"),
    ("CSLB LICENSE RENEWAL", "Taxes & Licenses", "hard", "contractor license board"), ("CA DEPT PESTICIDE REG LICENSE", "Taxes & Licenses", "hard", "pest-control license"),
    ("CITY OF SAN MATEO BUSINESS TAX", "Taxes & Licenses", "easy", "city business tax"), ("SAN MATEO CO ASSESSOR PROPERTY TAX", "Taxes & Licenses", "easy", "property tax"),
    ("CA SOS STATEMENT OF INFO", "Taxes & Licenses", "hard", "state filing, abbreviated"), ("COUNTY AG COMMISSIONER PEST CTRL REG", "Taxes & Licenses", "hard", "pest-control registration"),
    # Bank Charges
    ("MONTHLY SERVICE FEE", "Bank Charges", "easy", "bank fee"), ("WIRE TRANSFER FEE", "Bank Charges", "hard", "bank fee with TRANSFER"),
    ("OVERDRAFT FEE", "Bank Charges", "easy", "bank fee"), ("NSF RETURNED ITEM FEE", "Bank Charges", "easy", "bank fee"),
    ("STOP PAYMENT FEE", "Bank Charges", "easy", "bank fee"), ("FOREIGN TRANSACTION FEE", "Bank Charges", "easy", "bank fee"),
    ("ANALYSIS SERVICE CHARGE", "Bank Charges", "hard", "account analysis fee"), ("REMOTE DEPOSIT CAPTURE FEE", "Bank Charges", "hard", "bank fee with DEPOSIT"),
    ("ACH ORIGINATION MONTHLY FEE", "Bank Charges", "hard", "bank fee with ACH"), ("INCOMING WIRE FEE", "Bank Charges", "easy", "bank fee"),
    # Interest Expense
    ("LOAN INTEREST PAYMENT - INT ONLY", "Interest Expense", "easy", "interest only"), ("LINE OF CREDIT INTEREST CHARGE", "Interest Expense", "easy", "interest"),
    ("INTEREST CHARGE ON LOAN 0042", "Interest Expense", "easy", "interest"), ("OD LINE INTEREST", "Interest Expense", "hard", "overdraft line interest, abbreviated"),
    # Computer Repairs
    ("GEEK SQUAD BEST BUY REPAIR", "Computer Repairs", "easy", "computer repair"), ("UBREAKIFIX SAN MATEO", "Computer Repairs", "hard", "device repair, squashed"),
    ("SQ *PENINSULA PC REPAIR", "Computer Repairs", "easy", "computer repair"), ("APPLE STORE R102 GENIUS BAR REPAIR", "Computer Repairs", "easy", "computer repair"),
    # Dues & Subscriptions
    ("ADOBE *CREATIVE CLD", "Dues & Subscriptions", "easy", "software subscription"),
    ("DROPBOX*BUSINESS", "Dues & Subscriptions", "easy", "software subscription"), ("MICROSOFT*365 BUSINESS", "Dues & Subscriptions", "easy", "software subscription"),
    ("GOOGLE *WORKSPACE_CRAIGSD", "Dues & Subscriptions", "easy", "software subscription"), ("ZOOM.US 888-799-9666", "Dues & Subscriptions", "easy", "software subscription"),
    ("CALIFORNIA LANDSCAPE CONTRACTORS ASSN DUES", "Dues & Subscriptions", "easy", "trade association dues"), ("NALP MEMBERSHIP RENEWAL", "Dues & Subscriptions", "hard", "trade association, acronym"),
    ("JOBBER SUBSCRIPTION", "Dues & Subscriptions", "easy", "field-service software"), ("COSTCO MEMBERSHIP FEE", "Dues & Subscriptions", "hard", "store membership, store name"),
    ("SLACK T0412X8", "Dues & Subscriptions", "hard", "software, no category word"), ("PAYPAL *CANVA", "Dues & Subscriptions", "hard", "design software through PayPal"),
    ("SAN MATEO CHAMBER OF COMMERCE", "Dues & Subscriptions", "hard", "chamber dues"),
    # Sprinklers and Drip Systems
    ("EWING IRRIGATION PRODUCTS", SD, "easy", "irrigation supplier"), ("HORIZON DISTRIBUTION #12", SD, "hard", "irrigation distributor, no category word"),
    ("SPRINKLER WAREHOUSE.COM", SD, "easy", "sprinkler parts"), ("DRIPWORKS INC", SD, "easy", "drip irrigation"),
    ("PENINSULA IRRIGATION SUPPLY", SD, "easy", "irrigation supplier"), ("RAIN BIRD STORE", SD, "hard", "sprinkler brand"),
    # Plants and Soil
    ("SAN MATEO SOIL & MULCH", PS, "easy", "soil yard"), ("MONROVIA NURSERY CO", PS, "easy", "wholesale nursery"),
    ("SUNSET NURSERY WHOLESALE", PS, "easy", "wholesale nursery"), ("BAYSIDE TOPSOIL & COMPOST", PS, "easy", "soil yard"),
    ("DELTA BLUEGRASS CO", PS, "hard", "sod grower"), ("GREEN ACRES WHOLESALE PLANTS", PS, "easy", "plants"),
    ("SQ *SAN MATEO SOIL & MUL", PS, "hard", "Square, truncated"), ("KELLOGG GARDEN PRODUCTS", PS, "hard", "soil brand"),
    ("SOD FARMS WEST TURF DELIVERY", PS, "easy", "sod"),
    # Fountain and Garden Lighting
    ("VOLT LANDSCAPE LIGHTING", "Fountain and Garden Lighting", "easy", "landscape lighting"), ("FX LUMINAIRE", "Fountain and Garden Lighting", "hard", "landscape-lighting brand"),
    ("GARDEN FOUNTAINS DIRECT", "Fountain and Garden Lighting", "easy", "fountains"), ("OUTDOOR LIGHTING SUPPLY CO", "Fountain and Garden Lighting", "easy", "outdoor lighting"),
    # Decks and Patios
    ("PACIFIC DECK & PATIO SUPPLY", DP, "easy", "decking"), ("BELGARD PAVERS", DP, "hard", "paver brand"),
    ("TREX DECKING ORDER", DP, "easy", "decking"), ("PACIFIC COAST PAVERS", DP, "easy", "pavers"),
    # Lawyer / Bookkeeper / Accounting
    ("SMITH & LEE ATTORNEYS AT LAW", "Lawyer", "easy", "law firm"), ("LAW OFFICE OF J PATEL", "Lawyer", "easy", "law firm"),
    ("MORALES LAW GROUP", "Lawyer", "easy", "law firm"),
    ("BENCH ACCOUNTING BOOKKEEPING", "Bookkeeper", "hard", "bookkeeping service with ACCOUNTING in the name"), ("PILOT.COM BOOKKEEPING", "Bookkeeper", "easy", "bookkeeping service"),
    ("IN *DIANAS BOOKKEEPING SVC", "Bookkeeper", "easy", "bookkeeper"),
    ("H&R BLOCK TAX PREP", "Accounting", "easy", "tax preparation"), ("JACKSON HEWITT TAX SVC", "Accounting", "easy", "tax preparation"),
    ("IN *CHEN & ASSOC CPAS", "Accounting", "easy", "CPA firm"), ("ROSS CPA GROUP", "Accounting", "easy", "CPA firm"),
    # Penalties & Settlements
    ("FRANCHISE TAX BD LATE PENALTY", "Penalties & Settlements", "easy", "tax penalty"), ("CITY OF SAN MATEO PARKING CITATION", "Penalties & Settlements", "easy", "parking ticket"),
    ("SFMTA CITATION PAYMENT", "Penalties & Settlements", "easy", "parking ticket"), ("CA EDD PENALTY ASSESSMENT", "Penalties & Settlements", "easy", "tax penalty"),
    # Rent or Lease
    ("PUBLIC STORAGE #2241", "Rent or Lease", "easy", "storage unit rent"), ("EXTRA SPACE STORAGE 0412", "Rent or Lease", "easy", "storage unit rent"),
    ("PENINSULA YARD LEASE MONTHLY RENT", "Rent or Lease", "easy", "yard rent"), ("REGUS SAN MATEO", "Rent or Lease", "hard", "office space, no category word"),
    # Utilities (Other) / Gas and Electric
    ("CAL WATER SERVICE ACH", "Utilities (Other)", "easy", "water utility"), ("MID-PENINSULA WATER DIST", "Utilities (Other)", "easy", "water utility"),
    ("ESTERO MUNI IMPROVEMENT DIST", "Utilities (Other)", "hard", "water district, no category word"), ("SAN MATEO SEWER SERVICE CHG", "Utilities (Other)", "easy", "sewer"),
    ("PENINSULA CLEAN ENERGY", "Gas and Electric", "hard", "community electricity provider"),
    # Cost of Labor / Freight / Equipment Repairs
    ("LABOR READY TEMP STAFFING", "Cost of Labor (Other)", "easy", "temp labor"), ("PEOPLEREADY #1123", "Cost of Labor (Other)", "hard", "temp labor, no category word"),
    ("TRUEBLUE STAFFING", "Cost of Labor (Other)", "easy", "temp labor"),
    ("FEDEX FREIGHT INC", "Freight and Forwarding Charges", "easy", "freight carrier"), ("ESTES EXPRESS LINES", "Freight and Forwarding Charges", "hard", "freight carrier, no category word"),
    ("OLD DOMINION FREIGHT", "Freight and Forwarding Charges", "easy", "freight carrier"), ("XPO LOGISTICS FREIGHT", "Freight and Forwarding Charges", "easy", "freight carrier"),
    ("SEQUOIA SMALL ENGINE REPAIR", "Equipment Repairs", "easy", "mower repair"), ("BELMONT MOWER & SAW SERVICE", "Equipment Repairs", "easy", "mower repair"),
    ("BAY HYDRAULIC HOSE REPAIR", "Equipment Repairs", "easy", "equipment repair"),
    # Automobile / Building / Office / Stationery / Promotional
    ("SPARKLE CAR WASH", "Automobile (Other)", "easy", "car wash"), ("SAN MATEO SMOG CHECK", "Automobile (Other)", "easy", "smog check"),
    ("AUTOZONE 3321", "Automobile (Other)", "easy", "auto parts"), ("MISTER CAR WASH #212", "Automobile (Other)", "easy", "car wash"),
    ("PENINSULA GARAGE DOOR REPAIR", "Building Repairs", "hard", "repair to the company's building"),
    ("SHRED-IT SHREDDING SVC", "Office Expenses", "hard", "office service"), ("CULLIGAN WATER COOLER RENTAL", "Office Expenses", "hard", "office water, RENTAL in the name"),
    ("CHECKS UNLIMITED ORDER", "Stationery & Printing", "hard", "printed checks"), ("MINUTEMAN PRESS PRINTING", "Stationery & Printing", "easy", "print shop"),
    ("4IMPRINT PROMO PRODUCTS", "Promotional", "easy", "branded giveaways"),
    # NONE: not an expense, or too little information
    ("ONLINE TRANSFER TO SAVINGS XXXX441", "NONE", "easy", "transfer"), ("OWNER DRAW TRANSFER", "NONE", "easy", "owner draw"),
    ("SBA LOAN PRINCIPAL PAYMENT", "NONE", "easy", "loan principal"), ("FORD COMMERCIAL TRUCK DOWN PAYMENT", "NONE", "hard", "fixed asset"),
    ("CHECK 1061", "NONE", "easy", "no information"), ("ATM WITHDRAWAL 1123 SAN MATEO", "NONE", "easy", "cash withdrawal"),
    ("VENMO PAYMENT 1023881", "NONE", "easy", "no payee"), ("SECURITY DEPOSIT NEW YARD LEASE", "NONE", "hard", "refundable deposit, an asset"),
    ("MASTERCARD AUTOPAY PAYMENT", "NONE", "easy", "card payment"), ("CDTFA SALES TAX PAYMENT", "NONE", "hard", "sales tax collected, a liability"),
    ("EFTPS FEDERAL TAX DEP 941", "NONE", "hard", "payroll tax deposit, a liability"), ("IRS ESTIMATED TAX 1040ES", "NONE", "hard", "the owner's personal income tax"),
    ("BOBCAT OF SAN JOSE MACHINE PURCHASE", "NONE", "hard", "equipment purchase, a fixed asset"), ("JOHN DEERE FINANCIAL LOAN PMT", "NONE", "hard", "equipment loan"),
    ("KUBOTA CREDIT CORP PMT", "NONE", "hard", "equipment loan"), ("WIRE TRANSFER OUT REF 22813", "NONE", "easy", "no payee"),
    ("CASH WITHDRAWAL BRANCH", "NONE", "easy", "cash withdrawal"), ("AMEX EPAYMENT ACH PMT", "NONE", "easy", "card payment"),
    ("CAPITAL ONE CRCARDPMT", "NONE", "hard", "card payment, squashed"), ("TRANSFER TO OWNER PERSONAL CHK", "NONE", "easy", "owner draw"),
    ("ZELLE TO EMPLOYEE ADVANCE J RUIZ", "NONE", "hard", "employee advance, an asset"), ("WITHDRAWAL", "NONE", "easy", "no information"),
    ("REFUND TO CUSTOMER AMYS BIRD SANCTUARY", "NONE", "hard", "a refund of income"), ("CHASE MORTGAGE PAYMENT", "NONE", "hard", "loan payment"),
    ("TOYOTA FINANCIAL SVCS PMT", "NONE", "hard", "vehicle loan"), ("ONLINE PAYMENT THANK YOU", "NONE", "hard", "card payment wording"),
    ("GUSTO TAX IMPOUND", "NONE", "hard", "payroll taxes held by the payroll provider"), ("ZELLE TO 4159981234", "NONE", "easy", "no payee"),
    ("FIDELITY INVESTMENTS TRANSFER", "NONE", "hard", "transfer to an investment account"), ("PURCHASE OF CD #22813", "NONE", "hard", "a certificate of deposit, an asset"),
]

# (description, lean, acceptable alternatives, note)
ACCOUNT_DEBATABLE = [
    ("INTUIT *QUICKBOOKS ONLINE", "Dues & Subscriptions", ["Accounting", "Office Expenses"], "accounting software: a subscription, or an accounting cost"),
    ("JIFFY LUBE #1882", "Automobile (Other)", ["Maintenance and Repair (Other)", "Equipment Repairs"], "oil change for the truck"),
    ("STARBUCKS STORE 05521", "Meals and Entertainment", ["Travel Meals"], "coffee, purpose unknown"),
    ("STAPLES 00112", "Office Expenses", ["Supplies", "Stationery & Printing"], "office store"),
    ("VISTAPRINT.COM", "Stationery & Printing", ["Advertising", "Promotional"], "business cards or flyers"),
    ("SUNBELT RENTALS #422", "Equipment Rental (Job Expenses)", ["Equipment Rental"], "two equipment rental accounts"),
    ("UNITED RENTALS 0412", "Equipment Rental (Job Expenses)", ["Equipment Rental"], "two equipment rental accounts"),
    ("HOME DEPOT #0627", JM, ["Supplies", "Purchases", PS], "general store"),
    ("LOWES #01234", JM, ["Supplies", "Purchases", PS], "general store"),
    ("SITEONE LANDSCAPE SUPPLY", JM, [PS, SD, "Supplies"], "sells plants, irrigation and hardscape"),
    ("LEGALZOOM.COM", "Legal & Professional Fees (Other)", ["Lawyer", "Taxes & Licenses"], "online legal filings"),
    ("THUMBTACK *LEAD FEE", "Advertising", ["Commissions & fees"], "pay-per-lead"),
    ("ANGI LEADS", "Advertising", ["Commissions & fees"], "pay-per-lead"),
    ("SQ *SQUARE PROCESSING FEES", "Commissions & fees", ["Bank Charges"], "card processing fee"),
    ("INTUIT PAYMENTS FEE", "Commissions & fees", ["Bank Charges"], "card processing fee"),
    ("COMCAST BUSINESS", "Telephone", ["Utilities (Other)"], "internet and phone"),
    ("UPS STORE 4412 SHIPPING", "Postal Expenses", ["Freight and Forwarding Charges"], "parcel shipping"),
    ("FEDEX OFFICE PRINT 0512", "Stationery & Printing", ["Postal Expenses", "Office Expenses"], "print or ship"),
    ("HMSHOST SFO AIRPORT", "Travel Meals", ["Meals and Entertainment"], "airport food, trip unknown"),
    ("FASTRAK TOLL AUTOPAY", "Automobile (Other)", ["Travel"], "bridge tolls"),
    ("DMV RENEWAL VEHICLE REG", "Taxes & Licenses", ["Automobile (Other)"], "vehicle registration"),
    ("MIDAS #2241 BRAKES", "Automobile (Other)", ["Maintenance and Repair (Other)"], "vehicle repair"),
    ("GUSTO NET PAY", "Salary", ["NONE", "Cost of Labor (Other)"], "payroll"),
    ("ZELLE TO JOSE MARTINEZ LABOR", "Cost of Labor (Other)", ["Installation (Job Expenses:Cost of Labor)", "NONE"], "a subcontractor's labor"),
    ("IN *BAY IRRIGATION INSTALLERS", "Installation (Job Expenses:Cost of Labor)", ["Cost of Labor (Other)", SD], "subcontracted installation"),
    ("COASTSIDE PROPANE DELIVERY", "Gas and Electric", ["Fuel", "Utilities (Other)"], "propane"),
    ("CITY OF PALO ALTO UTILITIES", "Utilities (Other)", ["Gas and Electric"], "multi-utility bill"),
    ("GRAINGER 112233", "Supplies", [JM, "Equipment Repairs"], "industrial supply"),
    ("HARBOR FREIGHT TOOLS 0412", "Supplies", [JM], "tools; FREIGHT in the name is the store's name"),
    ("COSTCO WHSE #0144", "Supplies", ["Office Expenses", "Meals and Entertainment", "Purchases"], "warehouse store"),
    ("CUSTOMINK T-SHIRTS", "Promotional", ["Supplies"], "logo crew shirts"),
    ("SAN MATEO HOME & GARDEN SHOW BOOTH", "Advertising", ["Promotional"], "trade show booth"),
    ("ROTO-ROOTER PLUMBING", "Building Repairs", ["Job Expenses (Other)", "Maintenance and Repair (Other)"], "own building or a client job"),
    ("LYNGSO GARDEN MATERIALS", PS, [DP, JM], "soil, rock and pavers"),
    ("NGUYEN & ROSS LLP", "Legal & Professional Fees (Other)", ["Lawyer", "Accounting"], "law or accounting firm"),
]
