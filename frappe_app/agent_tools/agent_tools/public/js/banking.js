// Banking helpers shared by the bank register (page/bank_register), the transaction view
// (page/transaction) and the General Ledger report, where each voucher number opens the transaction
// view (the document itself is one click further, from the arrow next to it or from the view).
frappe.provide("agent_tools.banking");

agent_tools.banking.ROLES = ["System Manager", "Accounts Manager", "Accounts User"];

agent_tools.banking.can_view = function () {
	return frappe.user && frappe.user.has_role(agent_tools.banking.ROLES);
};

// Where a register row stands against the bank: [label, indicator colour, what it means].
agent_tools.banking.STATUS = {
	reconciled: [__("Reconciled"), "green", __("In the books and on a reconciled bank line")],
	matched: [__("Matched"), "blue", __("In the books, tied to a bank line in part or cleared by hand")],
	unmatched: [__("No bank line"), "orange", __("In the books, but on no bank line yet")],
	recorded: [__("Recorded"), "gray", __("In the books, from before this account's bank lines begin")],
	pending: [__("Proposal pending"), "purple", __("The agent proposed how to post this bank line; it waits for review")],
	needs_person: [__("Needs a person"), "red", __("The agent couldn't decide, or its proposal was rejected")],
	to_review: [__("To review"), "yellow", __("A bank line nothing in the books accounts for yet")],
};

agent_tools.banking.pill = function (status) {
	const s = agent_tools.banking.STATUS[status];
	if (!s) return "";
	return `<span class="indicator-pill no-indicator-dot ${s[1]}" title="${frappe.utils.escape_html(s[2])}">${s[0]}</span>`;
};

agent_tools.banking.route = function (voucher_type, voucher_no) {
	return `/desk/transaction/${encodeURIComponent(voucher_type)}/${encodeURIComponent(voucher_no)}`;
};

agent_tools.banking.doc_route = function (doctype, name) {
	return `/desk/${frappe.router.slug(doctype)}/${encodeURIComponent(name)}`;
};

// The General Ledger (where the P&L drills down to): the voucher number opens the transaction view,
// and a small arrow next to it still opens the document. ERPNext's report script assigns
// frappe.query_reports["General Ledger"] when the report first loads; the setter wraps it then.
(function () {
	const REPORT = "General Ledger";
	frappe.provide("frappe.query_reports");
	const wrap = (report) => {
		if (!report || report.__agent_tools_wrapped) return report;
		const inner = report.formatter;
		report.formatter = function (value, row, column, data, default_formatter) {
			const out = inner ? inner.apply(this, arguments) : default_formatter(value, row, column, data);
			if (column.fieldname !== "voucher_no" || !data || !data.voucher_type || !data.voucher_no || !agent_tools.banking.can_view())
				return out;
			const esc = frappe.utils.escape_html;
			return `<a href="${agent_tools.banking.route(data.voucher_type, data.voucher_no)}" title="${esc(__("View transaction"))}">${esc(data.voucher_no)}</a>`
				+ ` <a class="text-muted" href="${agent_tools.banking.doc_route(data.voucher_type, data.voucher_no)}" title="${esc(__("Open {0}", [__(data.voucher_type)]))}">&#8599;</a>`;
		};
		report.__agent_tools_wrapped = true;
		return report;
	};
	let current = wrap(frappe.query_reports[REPORT]);
	try {
		Object.defineProperty(frappe.query_reports, REPORT, {
			configurable: true,
			enumerable: true,
			get: () => current,
			set: (value) => { current = wrap(value); },
		});
	} catch (e) {
		// Leave the report as ERPNext ships it.
	}
})();
