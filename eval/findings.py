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

**Data custody decides whether Jev is in the mix at all.** Claude adds no new processor, since the agent already sends these lines to Anthropic. Jev adds a second processor whose standard terms let it keep derived data in perpetuity (see Data custody below). For the company whose reason to leave QuickBooks is custody, the plan is Claude only: Haiku for same_payee and voucher_match, Sonnet for the account choice and is_transfer. That costs about $1.40 a year at 720 calls per judgment ($0.04 + $0.04 for Haiku, $0.49 + $0.83 for Sonnet).

### Caveats

- **Two is_transfer labels clash with the context I gave.** I labeled every credit card payment "yes", but `company_accounts` lists only Mastercard and Visa, so "this Amex isn't ours" is a fair reading for `AMEX EPAYMENT` and `DISCOVER E-PAYMENT`. In production, pass the real card list and say whether an unknown card counts. The labels were left as set before the run.
- **The voucher_match question tells the model that code has checked that amounts and dates agree.** That's how the engine will ask it, but it seems to pull Opus, and Jev, toward "yes" on same-trade look-alikes.
- **Small sets.** There are about 50 scored cases per judgment, so one wrong case moves accuracy by about 2 points, and a 3-run disagreement on one case moves consistency by about 2 points. Treat gaps under 4 points as noise.
- **Labels not yet reviewed by a person.** Every label was set by construction by the case author, a Claude subagent, when the case was written. No bookkeeper has reviewed them yet. A few account labels are arguable (QuickBooks Online as Dues & Subscriptions rather than Accounting, Dropbox rather than Office Expenses). The genuinely debatable cases are scored separately.
- **Claude's probabilities are self-reported**, and they bunch at a few values (0.1, 0.2, 0.9, 0.95). That's fine for an escalation band, but too coarse to tune a threshold finely. Haiku's stated P(yes) contradicted its own answer in 3 of 501 calls.
- **No temperature 0.** The Claude runs used default sampling with the lowest thinking setting each model accepts. Even so, Sonnet and Opus agreed with themselves on 98% to 100% of cases.
"""

# v2: written by hand from the 2026-11-25 v2 run (eval/v2/report.md). report_v2.py puts the part before the
# "<!-- v1 -->" marker under "When each comes into play" and the rest under "What changed from v1".
FINDINGS_V2 = """
### The short version

All numbers are from the held-out test set. Brackets are 95% intervals. "Significant" means a paired bootstrap of the difference excludes 0, and every significant difference cited here also survives the Holm correction.

- **Sonnet 5.5 is the model to use for all four judgments.** It's the most accurate or tied for it on every judgment, and Opus 5.5 is never significantly better.
  - It meets the bar on three judgments, two of them with confidence: same_payee 99.7% [97.7, 100.0] and the account choice 99.5% [96.6, 99.9]. On is_transfer it scored 100.0% [97.7, 100.0], but can't clear the bar with confidence (see below).
  - At 720 calls a year per judgment it costs about $3.14 a year for all four ($0.76 + $0.48 + $1.01 + $0.89).
- **voucher_match has no model that meets the bar, as labeled.**
  - The best is Sonnet at 95.3% [91.9, 97.3] accuracy with 90.9% precision.
  - Every Claude model says "yes" to near-miss names when told that amounts and dates already agree: `JOHN MILTON` for John Melton, `MARK CHOI` for Mark Cho, `SEITZ ROOFING` for Pam Seitz, `WARRIOR AUTO BODY` for Diego's Road Warrior Bodyshop.
  - 9 of these test cases are on the label-review list. If Nathan's review reversed all 9, Sonnet would reach 97.8% accuracy and 96.7% precision and meet the bar. No other model would.
  - **This judgment's verdict waits on the review.**
- **Cheaper models fall short where v1 said they were enough.**
  - Haiku 5.5 meets the bar on same_payee (97.7%) and is_transfer (95.1%), but clears neither with confidence. It is significantly behind Sonnet on both: 2.0 points [0.5, 3.8] and 4.9 points [2.1, 8.4].
  - On the account choice Haiku drops to 86.7% [80.2, 91.3], and to 71.5% on hard cases.
- **Jev meets the bar nowhere.** It is the fastest by a factor of ten (about 85 ms against 0.9 to 1.4 s) and nearly free, but its precision is 80.7% to 89.1% on every yes/no judgment. It says yes to the look-alikes the vetoes exist to catch. Its edge is graded probabilities, and those are useful only as a first pass (see escalation).
- **Opus 5.5 at low effort is no better than Sonnet** on any judgment, at about twice the price. Sonnet minus Opus is -0.3 to +2.4 points, and none of the four differences is significant. It's the agent's model, not the engine's.

### Per judgment

| Judgment | Recommended | Why | Escalation, if a cheap model runs first |
|---|---|---|---|
| same_payee (the collision veto) | **Sonnet 5.5** | 99.7% [97.7, 100.0], precision 99.5%; clears the bar with confidence. Haiku meets the bar (97.7%) but is significantly less accurate. Jev's precision is 86.4%. | Haiku then Sonnet on 0.3 to 0.7 gives 98.5% with 3.0% escalated, $0.09 per 1,000. Jev then Haiku gives 97.4% with 13.1% escalated. At $0.76 a year, Sonnet alone is simpler. |
| account_for_new_payee | **Sonnet 5.5** | 99.5% [96.6, 99.9]; clears with confidence. Opus 98.6%. Haiku (86.7%) and Jev (86.2%) both miss the 90% bar, mostly on hard cases: brand names with no category word, and liabilities that look like expenses (EFTPS deposits, estimated tax). | Not needed. Jev then Sonnet below P = 0.6 reaches only 95.2%. |
| is_transfer | **Sonnet 5.5** | 100.0% [97.7, 100.0] with the stated rule. Opus 99.6%. Haiku 95.1% with 100% precision but 85.2% recall: it misses own-card payments, the safe direction. Jev's precision is 89.1%: it answers yes to cards that aren't on the company's list (`BK OF AMER VISA` for a company whose Visa is Chase). | Jev then Sonnet on 0.3 to 0.7 gives 97.3%, precision 97.5%, 8.4% escalated. |
| voucher_match | **Sonnet 5.5, pending the label review** | Best accuracy (95.3%) and 100% recall, but precision 90.9%, below the bar. Its errors are the flagged near-miss names. Jev's 3-level Score (94.2%) does better than its yes/no Noul (88.1%), the reverse of v1. | Jev then Sonnet, with the band tuned on dev (0.5 to 0.9), gives 97.1% with 95.4% precision on test, but escalates 30.3%. The fixed band gives 92.6%. |

**Why no model clears is_transfer with confidence.** Precision is measured on the "yes" answers alone, and the test set has 54 real transfers. Even 54 out of 54 has a Wilson lower bound of 93.4%, under the 95% bar. About 75 positives would be needed for a perfect score to clear it. That's a limit of the set, not of the models, and the next version should add own-account cases.

**Data custody still decides whether Jev is in the mix at all.** The agent already sends these lines to Anthropic, so a Claude judgment adds no processor. Jev adds one whose standard terms keep derived data indefinitely. On v2's numbers Jev doesn't earn a place on accuracy either, except as a fast first pass in front of Claude.

### Caveats

- **Labels by an AI case author, not yet reviewed by a person.** The case author, a Claude subagent running Opus 5.5, set every label by construction when it wrote the case. That's the same family as three of the four models scored. If the author and the Claude models share a view of what counts as "the same business", the labels may favor Claude, and Jev's gap may be partly that.
  - 26 cases are flagged for review: 12 test, 1 dev and 13 debatable.
  - A 40-case random audit sample in `label_review.md` will give an unbiased estimate of label accuracy once reviewed.
- **The voucher_match question still tells the model that code checked amounts and dates.** That's how the engine asks it, and it pulls every model toward "yes" on near-miss names. Phrasing the question so it doesn't lean, or giving the bank's own payer name format, would be the next experiment.
- **Synthetic cases.** They come from a hand-written spec plus seeded wrappers. Real feeds will have formats this set lacks. The mix is about 60% hard by design, because the engine only asks about lines its rules couldn't decide.
- **Claude's probabilities are self-reported** and coarse (0.1, 0.2, 0.7, 0.8, 0.9 and so on). Thresholds tuned on them don't transfer well: see the next point.
- **Tuned bands overfit dev, as the split was meant to show.** Several bands chosen on dev did worse on test than v1's untuned 0.3 to 0.7. For Jev then Haiku on is_transfer, the tuned band gave 93.8% against the fixed band's 97.1%. v1's bands were tuned on the same data they reported, so they flattered themselves the same way. Use the fixed band unless a tuned one wins on test.
- **The run was stopped and resumed once** to record it for the demo video (see `AMENDMENTS.md`). The runner skips logged calls, so every case has exactly 3 runs per model and no call was double-counted.

<!-- v1 -->
**In one paragraph.** v1's main pick survives: Sonnet 5.5 is the model for these judgments, and Opus isn't worth twice the price. v1's cheaper picks don't.

- Haiku for same_payee still meets the bar, but Sonnet is significantly better.
- Jev for is_transfer fails once the question states the rule and some cards aren't on the list.
- Haiku for voucher_match fails, and so does every other model as labeled.

v1 couldn't have seen this. With about 50 cases, its 100% scores carried intervals reaching down to 92% or 93%. Its interval for Haiku on voucher_match was [92.4, 100.0], and v2's 93.1% sits inside it. v1's numbers weren't wrong; they were too imprecise to separate 93% from 100%.

The is_transfer fix worked as intended. Haiku went from 79.7% to 95.1% once the question said what an unlisted card means. Its v1 failure was mostly the ambiguous question, not the model.
"""
