// A transaction, read the way QuickBooks shows it: its type, payee, payment account, date, the
// category lines with their amounts and memos, the total, attachments, the bank lines it is tied to
// and the proposal that posted it. Read only; the document itself is one click away for accountants.
// The server side is agent_tools/banking.py (transaction).
//
// Route: /desk/transaction/<voucher type>/<name>, e.g. /desk/transaction/Journal Entry/ACC-JV-2026-00030,
// or /desk/transaction/Bank Transaction/<name> for a bank line.
frappe.pages["transaction"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Transaction"), single_column: true });
	wrapper.transaction = new TransactionView(page);
};
frappe.pages["transaction"].on_page_show = function (wrapper) {
	wrapper.transaction && wrapper.transaction.show();
};

class TransactionView {
	constructor(page) {
		this.page = page;
		this.$ = $(`<div class="txn-view"></div>`).appendTo(page.body);
	}

	async show() {
		const route = frappe.get_route();
		const voucher_type = route[1] && decodeURIComponent(route[1]);
		const voucher_no = route.slice(2).map(decodeURIComponent).join("/");
		if (!voucher_type || !voucher_no) {
			this.$.html(`<div class="txn-empty">${__("Open a transaction from the bank register or the General Ledger.")}
				<div style="margin-top:12px"><a class="btn btn-default btn-sm" href="/desk/bank-register">${__("Open Banking")}</a></div></div>`);
			return;
		}
		this.$.html(`<div class="txn-empty">${__("Loading…")}</div>`);
		let t;
		try {
			t = (await frappe.call({ method: "agent_tools.banking.transaction", type: "GET", args: { voucher_type, voucher_no } })).message;
		} catch (e) {
			this.$.html(`<div class="txn-empty">${__("This transaction can't be shown.")}</div>`);
			return;
		}
		this.t = t;
		this.render(t);
	}

	money(v) {
		return format_currency(v || 0, this.t.currency || "USD");
	}

	render(t) {
		const esc = frappe.utils.escape_html;
		const B = agent_tools.banking;
		const date = (d) => (d ? frappe.datetime.str_to_user(d) : "");
		const route = (vt, vn) => B.route(vt, vn);
		const cancelled = t.docstatus === 2;
		const status = t.is_bank_line ? t.status : t.reconciled;

		// The page's actions: the document itself, and the ledger for accountants.
		this.page.clear_actions_menu && this.page.clear_actions_menu();
		this.page.clear_menu();
		this.page.clear_primary_action();
		this.page.clear_secondary_action();
		this.page.set_title(t.payee ? `${__(t.kind)} · ${t.payee}` : `${__(t.kind)} ${t.voucher_no}`);
		this.page.set_secondary_action(__("Open {0}", [__(t.voucher_type)]), () => frappe.set_route("Form", t.voucher_type, t.voucher_no));
		if (!t.is_bank_line) {
			this.page.add_menu_item(__("Show in General Ledger"), () =>
				frappe.set_route("query-report", "General Ledger", {
					company: t.company, from_date: t.date, to_date: t.date, voucher_no: t.voucher_no, categorize_by: "",
				}));
		} else if (t.bank_status !== "Reconciled") {
			this.page.add_menu_item(__("Reconcile in ERPNext"), () => frappe.set_route("Form", "Bank Reconciliation Tool"));
		}
		if (t.account) this.page.add_menu_item(__("Open the {0} register", [t.account.account_name]), () =>
			frappe.set_route("bank-register", t.account.account));

		const fact = (label, value) => (value ? `<div class="txn-fact"><div class="txn-label">${label}</div><div>${value}</div></div>` : "");
		const account_link = (a) => (a ? `<a href="/desk/bank-register/${encodeURIComponent(a.account)}">${esc(a.account_name)}</a>` : "");
		let account_label = __("Payment account");
		if (t.account && t.account.kind === "Receivable") account_label = __("Customer account");
		else if (t.account && t.account.kind === "Payable") account_label = __("Supplier account");
		else if (t.account && t.account.direction === "in") account_label = t.account.kind === "Credit Card" ? __("Credited to") : __("Deposited to");

		const facts = [
			fact(__("Date"), date(t.date)),
			fact(t.voucher_type === "Sales Invoice" ? __("Customer") : t.voucher_type === "Purchase Invoice" ? __("Supplier") : __("Payee"), esc(t.payee || "")),
			t.from && t.from.length ? fact(__("Transfer from"), t.from.map((a) => account_link(a)).join(", ")) : "",
			t.to && t.to.length ? fact(__("Transfer to"), t.to.map((a) => account_link(a)).join(", ")) : "",
			t.account && !["Receivable", "Payable"].includes(t.account.kind) ? fact(account_label, account_link(t.account)) : "",
			t.account && ["Receivable", "Payable"].includes(t.account.kind) ? fact(account_label, esc(t.account.account_name)) : "",
			fact(t.voucher_type === "Payment Entry" || t.is_bank_line ? __("Reference no.") : __("No."), esc(t.number || "")),
			fact(__("Due date"), date(t.due_date)),
			t.outstanding != null && !t.is_bank_line && t.due_date ? fact(__("Balance due"), this.money(t.outstanding)) : "",
			fact(__("Company"), esc(t.company)),
		].join("");

		const memo = t.memo || (t.is_bank_line && t.payee ? t.description : "");
		this.$.html(`
			<div class="txn-card">
				<div class="txn-head">
					<div class="txn-title">
						<div class="txn-kind">${esc(__(t.kind))}${cancelled ? ` <span class="indicator-pill no-indicator-dot red">${__("Cancelled")}</span>` : ""}
							${status ? B.pill(status) : ""}</div>
						<h3>${esc(t.payee || t.description || t.voucher_no)}</h3>
						<div class="txn-voucher"><a href="${B.doc_route(t.voucher_type, t.voucher_no)}">${esc(__(t.voucher_type))} ${esc(t.voucher_no)}</a>
							${t.qbo_ref ? ` · <span title="${esc(__("Migrated from QuickBooks"))}">QuickBooks ${esc(t.qbo_ref)}</span>` : ""}</div>
					</div>
					<div class="txn-total">
						<div class="txn-label">${t.is_bank_line ? (t.amount < 0 ? __("Spent") : __("Received")) : __("Amount")}</div>
						<div class="txn-amount">${this.money(t.total)}</div>
					</div>
				</div>
				<div class="txn-facts">${facts}</div>
				${memo ? `<div class="txn-memo"><div class="txn-label">${t.is_bank_line ? __("Bank description") : __("Memo")}</div>${esc(memo)}</div>` : ""}
			</div>
			${this.lines(t)}
			${this.items(t)}
			${this.applied(t)}
			${this.bank(t)}
			${this.agent(t)}
			${this.attachments(t)}
			<div class="txn-foot text-muted">${__("Recorded by {0} on {1}", [esc(t.owner || ""), date((t.creation || "").slice(0, 10))])}</div>`);
	}

	lines(t) {
		const esc = frappe.utils.escape_html;
		if (t.is_bank_line || !t.lines.length) return "";
		const transfer = (t.from && t.from.length) || (t.to && t.to.length);
		if (transfer) return "";
		if (t.split) {
			const rows = t.lines.map((l, i) => `<tr><td class="txn-n">${i + 1}</td><td>${esc(l.account_name)}${l.party ? `<div class="txn-sub">${esc(l.party)}</div>` : ""}</td>
				<td class="txn-desc">${esc(l.description || "")}</td><td class="amt">${l.debit ? this.money(l.debit) : ""}</td><td class="amt">${l.credit ? this.money(l.credit) : ""}</td></tr>`).join("");
			return `<div class="txn-card"><h5>${__("Journal lines")}</h5><table class="txn-table">
				<thead><tr><th class="txn-n">#</th><th>${__("Account")}</th><th>${__("Description")}</th><th class="amt">${__("Debit")}</th><th class="amt">${__("Credit")}</th></tr></thead>
				<tbody>${rows}</tbody><tfoot><tr><td></td><td colspan="2">${__("Total")}</td><td class="amt">${this.money(t.total)}</td><td class="amt">${this.money(t.total)}</td></tr></tfoot></table></div>`;
		}
		const rows = t.lines.map((l, i) => `<tr><td class="txn-n">${i + 1}</td><td>${esc(l.account_name)}${l.party ? `<div class="txn-sub">${esc(l.party)}</div>` : ""}</td>
			<td class="txn-desc">${esc(l.description || "")}</td><td class="amt">${this.money(l.amount)}</td></tr>`).join("");
		return `<div class="txn-card"><h5>${__("Category details")}</h5><table class="txn-table">
			<thead><tr><th class="txn-n">#</th><th>${__("Category")}</th><th>${__("Description")}</th><th class="amt">${__("Amount")}</th></tr></thead>
			<tbody>${rows}</tbody><tfoot><tr><td></td><td colspan="2">${__("Total")}</td><td class="amt">${this.money(t.total)}</td></tr></tfoot></table></div>`;
	}

	items(t) {
		const esc = frappe.utils.escape_html;
		if (!t.items || !t.items.length) return "";
		const rows = t.items.map((l, i) => `<tr><td class="txn-n">${i + 1}</td><td>${esc(l.item || "")}${l.description && l.description !== l.item ? `<div class="txn-sub">${esc(frappe.utils.html2text ? frappe.utils.html2text(l.description) : l.description)}</div>` : ""}</td>
			<td class="amt">${l.qty}</td><td class="amt">${this.money(l.rate)}</td><td class="amt">${this.money(l.amount)}</td></tr>`).join("");
		return `<div class="txn-card"><h5>${__("Products and services")}</h5><table class="txn-table">
			<thead><tr><th class="txn-n">#</th><th>${__("Item")}</th><th class="amt">${__("Qty")}</th><th class="amt">${__("Rate")}</th><th class="amt">${__("Amount")}</th></tr></thead>
			<tbody>${rows}</tbody><tfoot><tr><td></td><td colspan="3">${__("Total")}</td><td class="amt">${this.money(t.grand_total)}</td></tr></tfoot></table></div>`;
	}

	applied(t) {
		const esc = frappe.utils.escape_html;
		if (!t.applied_to || !t.applied_to.length) return "";
		return `<div class="txn-card"><h5>${__("Applied to")}</h5>${t.applied_to.map((r) => `<div class="txn-row">
			<a class="grow" href="${agent_tools.banking.route(r.doctype, r.name)}">${esc(__(r.doctype))} ${esc(r.name)}</a>
			<span class="amt">${this.money(r.amount)}</span></div>`).join("")}</div>`;
	}

	bank(t) {
		const esc = frappe.utils.escape_html;
		const B = agent_tools.banking;
		const date = (d) => frappe.datetime.str_to_user(d);
		if (t.is_bank_line) {
			const rows = (t.payments || []).map((p) => `<div class="txn-row">
				<a class="grow" href="${B.route(p.voucher_type, p.voucher_no)}">${esc(__(p.voucher_type))} ${esc(p.voucher_no)}</a>
				<span class="amt">${this.money(p.amount)}</span></div>`).join("");
			const left = t.unallocated && t.allocated ? `<div class="txn-muted">${__("{0} of this line isn't matched yet.", [this.money(t.unallocated)])}</div>` : "";
			return `<div class="txn-card"><h5>${__("In the books")}</h5>${rows || `<div class="txn-muted">${__("Nothing in the books accounts for this bank line yet.")}</div>`}${left}</div>`;
		}
		const lines = (t.bank_lines || []).map((l) => `<div class="txn-row">
			<span class="txn-when">${date(l.date)}</span>
			<a class="grow" href="${B.route("Bank Transaction", l.name)}">${esc(l.bank_party_name || l.description || l.name)}</a>
			<span class="amt">${this.money(Math.abs(l.amount))}</span>
			${B.pill(l.status === "Reconciled" ? "reconciled" : "matched")}</div>`).join("");
		let none = __("Not matched to a bank line.");
		if (t.clearance_date) none = __("Cleared on {0}, without a bank line.", [date(t.clearance_date)]);
		return `<div class="txn-card"><h5>${__("Bank")}</h5>${lines || `<div class="txn-muted">${none}</div>`}</div>`;
	}

	agent(t) {
		const esc = frappe.utils.escape_html;
		const B = agent_tools.banking;
		const out = [];
		if (t.is_bank_line && t.proposal) {
			const p = t.proposal;
			out.push(`<div class="txn-proposal">${B.pill("pending")}
				${p.summary ? `<div class="txn-proposal-text">${esc(p.summary)}</div>` : `<div class="txn-proposal-text">${__("A proposal for this line is waiting for review.")}</div>`}
				${p.account_name ? `<div class="txn-muted">${__("Category")}: ${esc(p.account_name)}${p.confidence ? ` · ${__("Confidence {0}%", [Math.round(p.confidence)])}` : ""}</div>` : ""}
				${p.rationale ? `<div class="txn-muted">${esc(p.rationale)}</div>` : ""}
				${p.summary != null ? `<a class="btn btn-default btn-xs" href="${B.doc_route("Agent Proposal", p.name)}">${__("Review {0}", [esc(p.name)])}</a>` : ""}</div>`);
		}
		if (t.is_bank_line && t.status === "needs_person" && t.queue_reason) {
			out.push(`<div class="txn-proposal">${B.pill("needs_person")}<div class="txn-proposal-text">${esc(t.queue_reason)}</div></div>`);
		}
		for (const p of t.proposals || []) {
			out.push(`<div class="txn-row"><span class="grow">${__("Posted from agent proposal")} <a href="${B.doc_route("Agent Proposal", p.name)}">${esc(p.name)}</a>
				${p.summary ? `<span class="txn-muted"> · ${esc(p.summary)}</span>` : ""}</span>
				<span class="txn-muted">${p.reviewed_by ? __("approved by {0}", [esc(p.reviewed_by)]) : esc(__(p.status))}</span></div>`);
		}
		return out.length ? `<div class="txn-card"><h5>${__("Agent")}</h5>${out.join("")}</div>` : "";
	}

	attachments(t) {
		const esc = frappe.utils.escape_html;
		if (!t.attachments || !t.attachments.length) return "";
		return `<div class="txn-card"><h5>${__("Attachments")}</h5><div class="txn-files">${t.attachments.map((f) => `
			<a class="txn-file" href="${esc(f.file_url)}" target="_blank" rel="noopener">${frappe.utils.icon("attachment", "sm")}<span>${esc(f.file_name || f.file_url)}</span></a>`).join("")}</div></div>`;
	}
}
