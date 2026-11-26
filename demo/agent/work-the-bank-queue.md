Work the unreconciled bank transactions in our ERPNext company with the `eat` tools.

The rules engine has already filed proposals for every line it could decide (run_rules is safe to
call again; it skips what's filed, and says how many lines remain). Then:

1. Work the lines it left: list_needs_person, page by page. For each, look for an existing payment it
   matches, then at how the same payee was posted before, and file the proposal the evidence supports,
   with a rationale a bookkeeper can check. A customer or supplier paying an open invoice that has no
   payment recorded is propose_payment, not a match. Don't guess where there's no evidence.
2. Review what the rules engine filed in the Review and Hold tiers: review_queue, page by page. Each row
   says why it isn't Bulk, the payee it matched, and the description words that payee doesn't have.
   When one looks wrong (a different business that shares a payee's words, an amount far from what the
   payee usually costs), call flag_proposal with the concern and what it should be instead. Don't file
   a second proposal for that line.

You can't post anything yourself; a person reviews your proposals and your concerns in ERPNext. Finish
with a short table: each line you worked, what you proposed or flagged (or why you didn't), and what a
person needs to decide.
