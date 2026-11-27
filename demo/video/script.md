# Final video: narration draft for sign-off

Seven chapters, about 6 minutes of narration. Lines are written the way the voice will say them. **[reused]** lines are already voiced, so they cost nothing; **[new]** lines are the ElevenLabs spend, about 2,600 characters. Chapter titles become YouTube chapters, and each README section embeds its own.

One change from the outline: chapters 3 and 4 are swapped, so the footage runs in the order it was recorded: the queue gets worked, then the safety model and the approval.

## 1. The problem (0:00, about 0:25)

- **[new]** Businesses are leaving QuickBooks for ERPNext, an open-source ERP they can run themselves. Their data stays theirs, and AI agents aren't boxed in by a walled garden.
- **[new]** This project does two things. It moves a QuickBooks company to ERPNext with its full history, proven to the cent. Then it lets an AI agent work the books, without ever being able to write to them on its own.

## 2. The migration (about 2:00, all reused)

- **[reused]** QuickBooks Online to ERPNext. The full history, verified to the cent.
- **[reused]** This is a QuickBooks Online sandbox company. Intuit's sample data, plus two seeded years of history, from January 2024 to November 2026.
- **[reused]** Ninety accounts, with sub-accounts. Banks, cards, receivables, payables, income, expenses and equity.
- **[reused]** Invoices, payments, bills, expenses, deposits, transfers and journal entries. About three hundred in all.
- **[reused]** And QuickBooks' own trial balance, as of November 24th, 2026.
- **[reused]** The total is fifty-one thousand, ninety dollars and eighty-three cents. ERPNext has to match it, account by account.
- **[reused]** First, ERPNext is reset to an empty site.
- **[reused]** Extract takes a read-only snapshot of QuickBooks. Every record, and a trial balance for every month-end.
- **[reused]** Plan is a dry run. It lists every document to be created, for review. Nothing is written yet. Seven records that don't map exactly are flagged for a person. Nothing is guessed.
- **[reused]** Apply writes the plan to ERPNext, and stamps every document with its QuickBooks ID.
- **[reused]** Five hundred twelve documents, in about twenty-five seconds.
- **[reused]** Verify compares QuickBooks' trial balance with ERPNext's, account by account, at all thirty-five month-ends. Every difference is zero. Customer and vendor balances match too.
- **[reused]** Run apply again, and nothing is created twice.
- **[reused]** Now ERPNext's own trial balance report, for 2026. Same accounts, same balances.
- **[reused]** The total is fifty-one thousand, ninety dollars and eighty-three cents. The same to the cent.
- **[reused]** A QuickBooks parent that held its own postings becomes a group. Those postings move to a new account, labeled Other.
- **[reused]** Every record keeps its QuickBooks reference, so it traces back to the source.
- **[reused]** Each finished year is closed into Retained Earnings, with a Period Closing Voucher.
- **[reused]** Thirty-five month-ends. Three fiscal years. Zero difference.

## 3. Rules first, AI for the rest (about 0:55)

- **[reused]** An agent works the bank queue in ERPNext. Read-only by default, every write approved by a person, and every call audited.
- **[reused]** Two bank statements come in. Thirteen lines from checking, and three from the Mastercard.
- **[reused]** The rules engine runs first, with no model. Bank rules, transfers, matches to existing payments, and each payee's history.
- **[reused]** Fourteen scored proposals: seven Bulk, four Review, three Hold. The Mastercard payment pairs with the card statement's own line. The car wash is held as a possible duplicate: the same payee and amount are already booked on the card.
- **[reused]** Claude works only what's left, through the MCP server.
- **[reused]** Zoom has no match and no history, so Claude declines to guess, and asks the question a person has to answer.
- **[reused]** It also checks the rules engine's work, and says not to approve the car-wash match as filed.

## 4. The safety model (about 0:55)

- **[reused]** The agent's own API key can't write. A journal entry sent straight to the ledger gets a 403. It can only file proposals.
- **[reused]** In ERPNext, a person reviews each proposal: the date, the amount, the decision, and the confidence the server computed.
- **[reused]** Every row has Approve and Reject.
- **[reused]** Approving posts it through ERPNext's own bank reconciliation, as the person who approved it.
- **[reused]** The fuel charge is now reconciled, against a new journal entry.
- **[reused]** And every call the agent made, allowed or denied, is in the Agent Action Log, inside ERPNext.
- **[new]** Frappe's own assistant, Flow, acts with the full permissions of the person chatting, and keeps its AI key on the server. Here, the agent is its own read-only user, and ERPNext holds no AI key at all. A breached server has none to steal.

## 5. Choosing the model (about 1:00)

Footage: the eval run in the terminal, then slides drawn from `eval/v2/report.md`.

- **[new]** Four questions are left that rules can't settle alone. Is this the same payee? Which account fits a new one? Is this a transfer? Does this voucher match? So which model should answer them?
- **[new]** So we wrote a model eval. Eleven hundred ninety-six cases, with the method and the pass bar written down before any model ran. Four models answer every case three times, and every score carries a ninety-five percent confidence interval.
- **[new]** Sonnet answers three of the four. Same payee, ninety-nine point seven percent. The account choice, ninety-nine point eight. Transfers, a hundred percent.
- **[new]** Jev's precision was too low to trust its yes. Opus was never significantly better than Sonnet, at about twice the price. And Haiku first, escalating to Sonnet, scored lower, to save about two dollars a year.
- **[new]** On voucher matches, no model reached ninety-five percent precision, and a wrong match posts to the books. So look-alike matches go to a person. The other three judgments cost about two dollars and a quarter a year.

## 6. Scale and cost (about 1:00)

Footage: one Sonnet benchmark run, then slides drawn from `bench/results/report.md`.

- **[new]** What does the agent cost to run? Each benchmark run works one month of synthetic statements, end to end, and every line was generated with its answer.
- **[new]** The rules engine files eighty-six to eighty-eight percent of the lines, with no model. The agent works the rest. At three hundred lines a month, Sonnet costs about twenty-seven cents a month. About three dollars a year.
- **[new]** The benchmark also found real bugs. Each one was fixed, and measured again.
- **[new]** Matches that ERPNext couldn't reconcile are now refused when they're filed, with a tool that records the payment instead.
- **[new]** Every bank line now has a stored state. At two hundred thousand lines, not one was missed.
- **[new]** And the agent now reviews the rules engine's uncertain work. It flagged all six planted word-collision traps, where before it caught none.

## 7. Close (about 0:15)

- **[new]** A migration verified to the cent, an agent that can't write without a person, and a measurement behind every choice.
- **[reused]** Rules first, AI for the rest, and a person approves every write.
