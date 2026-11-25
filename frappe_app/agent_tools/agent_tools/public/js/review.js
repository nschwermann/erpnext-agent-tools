// Approve or reject Agent Proposals. Approval runs on the server, with the approver's permissions.
frappe.provide("agent_tools");

// opts.quick: a single row's Approve posts at once, like accepting a line in QuickBooks' bank feed.
agent_tools.review = function (names, action, done, opts = {}) {
	const run = (note) =>
		frappe
			.call({
				method: `agent_tools.api.${action}`,
				args: { names, note },
				freeze: !opts.quick,
				freeze_message: action === "approve" ? __("Applying...") : __("Rejecting..."),
			})
			.then((r) => {
				const rows = r.message || [];
				const failed = rows.filter((row) => row.status === "Failed");
				if (failed.length) {
					frappe.msgprint({
						title: __("{0} failed", [failed.length]),
						indicator: "red",
						message: failed.map((row) => `${row.name}: ${frappe.utils.escape_html(row.error || "")}`).join("<br>"),
					});
				} else {
					frappe.show_alert({ message: __("{0} {1}", [rows.length, action === "approve" ? __("applied") : __("rejected")]), indicator: "green" });
				}
				done && done(rows);
			});
	if (action === "reject") {
		// The note is optional; the agent reads it before proposing again.
		frappe.prompt({ fieldname: "note", fieldtype: "Small Text", label: __("Why? (optional, the agent sees this)") },
			(v) => run(v.note), __("Reject"), __("Reject"));
	} else if (opts.quick) {
		run();
	} else {
		frappe.confirm(__("Apply {0} proposal(s) now? Each one posts to the books as you.", [names.length]), () => run());
	}
};
