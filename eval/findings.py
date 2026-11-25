"""The written conclusions that report.py puts under "When each comes into play".

Written by hand from the 2026-11-25 run. Re-read the tables and update this text after any new run.
"""

FINDINGS = """
### The short version

- **Cost doesn't decide this at small-business volume.** At 720 model calls a year (300 lines a month, 20% needing a model), the dearest option, Opus 5.5, costs $1 to $2 a year per judgment. Jev costs about a cent. Accuracy, latency and data custody decide it.
- **Sonnet 5.5 is the only model that met the bar on all four judgments.** Opus 5.5 at low effort was no better, at twice the price, and it slipped on voucher_match.
- **Jev's edge is speed and real probabilities.** It answers in about 90 ms against 0.9 to 1.5 s for Claude, and its probabilities are graded enough to threshold. It met the bar on same_payee and is_transfer, and fell short on the account choice and voucher_match.
- **Haiku 5.5 is the cheap Claude.** It's perfect on same_payee and voucher_match and good on the account choice, but it fails is_transfer: it read the company's account list too literally and answered "no" to most card payments named by the issuer (Citi, Capital One, Barclaycard, US Bank, Wells Fargo), and its 3 runs disagreed on 6.5% of cases.

### Per judgment

| Judgment | Recommended | Why | Escalate when |
|---|---|---|---|
| same_payee (the collision veto) | **Haiku 5.5**, or Jev where its terms are acceptable | Haiku: 100% at $0.04 a year. Jev: 98.2%, the one miss being `EDDIE BAUER` vs `EDD` at P = 0.72, a collision the veto exists to catch. | With the standard 0.3 to 0.7 band, Jev then Haiku stays at 98.2% (Eddie Bauer sits at 0.72). Widened to 0.3 to 0.8, it reaches 100% for $0.02 per 1,000, with 8.9% of calls passed on. That band was picked on this same data. |
| account_for_new_payee | **Sonnet 5.5** | 100%, against Haiku's 94.0% and Jev's 89.3%. Thanks to the cached chart it's the cheapest judgment for Sonnet: $0.49 a year. Jev mixed up software subscriptions (Dropbox, QuickBooks), tax preparation and dump fees. | Not needed. The cheap alternative is Haiku first, escalating to Sonnet below P = 0.6: 96.0%, 6.7% escalated. |
| is_transfer | **Jev or Sonnet 5.5**, after code checks the known own-account names | Jev and Sonnet both scored 95.7%, and Opus 98.6%. Every miss by those three is on `AMEX EPAYMENT` or `DISCOVER E-PAYMENT` (see the caveat below). Without those two cases, all three score 100%. | Jev P between 0.3 and 0.7: ask Opus (98.6%, 8.7% escalated, $0.44 per 1,000). |
| voucher_match | **Haiku 5.5** | 100% at $0.04 a year. Jev's precision is 85.7%: it said yes at 0.5 to 0.75 to look-alikes (Hall of Fame vs Hall Properties, Robertson Tire, Eddie Bauer vs EDD, a Diego Rodriguez deposit vs a check to Diego's bodyshop). Its 3-level Score did worse (88.7%). | If Jev runs first: the 0.3 to 0.7 band to Haiku gives 97.9%, and 0.3 to 0.75 gives 100% with 19.9% of calls passed on (a band picked on this same data). |

**Where Opus earns its place:** not on these four. On these short, closed questions at low effort, it matched Sonnet on the account choice, edged it on is_transfer, and did worse on voucher_match. It answered yes to `SHELL OIL` vs "QBO Cash Chin's Gas and Oil" at 0.68 to 0.72 on every run. It's the escalation target only for is_transfer, where it was the most accurate. Opus belongs to the agent that works the queue, not to the engine's judgment calls.

**Data custody decides whether Jev is in the mix at all.** Claude adds no new processor, since the agent already sends these lines to Anthropic. Jev adds a second processor whose standard terms let it keep derived data in perpetuity (see Data custody below). For the company whose reason to leave QuickBooks is custody, the plan is Claude only: Haiku for same_payee and voucher_match, Sonnet for the account choice and is_transfer. That costs about $2.50 a year at 720 calls per judgment.

### Caveats

- **Two is_transfer labels clash with the context I gave.** I labeled every credit card payment "yes", but `company_accounts` lists only Mastercard and Visa, so "this Amex isn't ours" is a fair reading for `AMEX EPAYMENT` and `DISCOVER E-PAYMENT`. In production, pass the real card list and say whether an unknown card counts. The labels were left as set before the run.
- **The voucher_match question tells the model that code has checked that amounts and dates agree.** That's how the engine will ask it, but it seems to pull Opus, and Jev, toward "yes" on same-trade look-alikes.
- **Small sets.** There are about 50 scored cases per judgment, so one wrong case moves accuracy by about 2 points, and a 3-run disagreement on one case moves consistency by about 2 points. Treat gaps under 4 points as noise.
- **Labels by one person.** Every label is mine, set by construction. A few account labels are arguable (QuickBooks Online as Dues & Subscriptions rather than Accounting, Dropbox rather than Office Expenses). The genuinely debatable cases are scored separately.
- **Claude's probabilities are self-reported**, and they bunch at a few values (0.1, 0.2, 0.9, 0.95). That's fine for an escalation band, but too coarse to tune a threshold finely. Haiku's stated P(yes) contradicted its own answer in 3 of 501 calls.
- **No temperature 0.** The Claude runs used default sampling with the lowest thinking setting each model accepts. Even so, Sonnet and Opus agreed with themselves on 98% to 100% of cases.
"""
