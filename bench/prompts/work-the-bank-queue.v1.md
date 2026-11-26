Work the unreconciled bank transactions in our ERPNext company with the `eat` tools.

The rules engine has already filed proposals for every line it could decide (run_rules is safe to
call again; it skips what's filed). Work the lines it left: look for an existing payment each one
matches, then at how the same payee was posted before, and file the proposal the evidence supports,
with a rationale a bookkeeper can check. Don't guess where there's no evidence. If something the
rules engine filed looks wrong to you, say so.

You can't post anything yourself; a person reviews your proposals in ERPNext. Finish with a short
table: each line you worked, what you proposed (or why you didn't), and what a person needs to decide.
