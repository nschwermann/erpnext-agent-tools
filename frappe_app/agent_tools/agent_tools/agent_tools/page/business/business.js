// Business: the books at a glance, apart from Money. The server side is agent_tools/business.py.
frappe.pages["business"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Business"), single_column: true });
	wrapper.business = new BusinessPage(page);
};
frappe.pages["business"].on_page_show = function (wrapper) {
	wrapper.business && wrapper.business.refresh();
};

class BusinessPage {
	constructor(page) {
		this.page = page;
		this.month = frappe.datetime.get_today().slice(0, 7);
		this.company = null;
		this.$ = $(`<div class="money-page"></div>`).appendTo(page.body);
		this.$body = $(`<div></div>`).appendTo(this.$);
		page.set_secondary_action(__("Banking"), () => frappe.set_route("bank-register"));
		page.add_menu_item(__("Chart of accounts"), () => frappe.set_route("Tree", "Account"));
		page.add_menu_item(__("Journal entries"), () => frappe.set_route("List", "Journal Entry"));
		page.add_menu_item(__("Customers"), () => frappe.set_route("List", "Customer"));
		page.add_menu_item(__("Suppliers"), () => frappe.set_route("List", "Supplier"));
		page.add_menu_item(__("Full accounting menu"), () => frappe.set_route("accounting"));
	}

	async refresh() {
		const o = (await frappe.call("agent_tools.business.overview", { company: this.company, month: this.month })).message;
		this.company = o.company;
		const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
		const money = (v) => format_currency(v || 0, o.currency || "USD");
		const card = (label, value, note, cls = "") =>
			`<div class="money-card"><div class="label">${label}</div><div class="value ${cls}">${value}</div>${note ? `<div class="money-muted">${note}</div>` : ""}</div>`;
		const qs = (filters) => (Object.keys(filters).length ? "?" + new URLSearchParams(filters).toString() : "");
		const report = (name, filters = {}) => `/desk/query-report/${encodeURIComponent(name)}${qs(filters)}`;
		const list = (doctype, filters = {}) => `/desk/${frappe.router.slug(doctype)}${qs(filters)}`;
		const c = { company: o.company };
		const [y, m] = o.month.split("-").map(Number);
		const monthLabel = new Date(y, m - 1, 1).toLocaleString(undefined, { month: "long", year: "numeric" });
		const t = o.todo;
		const todo = [
			[t.bank_lines, __("bank lines to work"), list("Bank Transaction", { company: o.company, status: "Unreconciled" })],
			[t.proposals, __("agent proposals to review"), list("Agent Proposal", { company: o.company, status: "Pending" })],
			[t.invoices.count, __("unpaid invoices · {0}", [money(t.invoices.total)]), report("Accounts Receivable", c)],
			[t.bills.count, __("bills to pay · {0}", [money(t.bills.total)]), report("Accounts Payable", c)],
		].filter((r) => r[0]);
		const register = (ledger) => `/desk/bank-register${ledger ? "/" + encodeURIComponent(ledger) : ""}`;
		const links = [
			[__("Banking"), __("Each bank and card account's register"), register()],
			[__("Profit and loss"), __("Income and expenses by account"), report("Profit and Loss Statement", c)],
			[__("Balance sheet"), __("What the business has and owes"), report("Balance Sheet", c)],
			[__("General ledger"), __("Every posting"), report("General Ledger", c)],
			[__("Books vs bank"), __("Do the books match the bank?"), report("Books vs Bank", c)],
			[__("Bank reconciliation"), __("Match bank lines to entries"), "/desk/bank-reconciliation-tool"],
			[__("Agent proposals"), __("What the agent wants to post"), list("Agent Proposal", { status: "Pending" })],
			[__("Sales invoices"), "", list("Sales Invoice")],
			[__("Owner activity"), __("The owner's income and money to or from the business"), report("Owner Activity")],
		];
		if (o.is_owner) links.push([__("Bank connections"), __("Plaid logins and their accounts"), list("Bank Connection")]);

		this.$body.html(`
			${o.companies.length > 1 ? `<select class="form-control input-sm" style="max-width:260px;margin-bottom:12px" data-company>
				${o.companies.map((n) => `<option ${n === o.company ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>` : ""}
			<div class="money-cards">
				${card(__("In the bank"), money(o.cash), __("per the books"))}
				${card(__("Owed on cards"), money(o.owed), __("per the books"))}
				${card(__("Profit this year"), money(o.this_year.profit), __("{0} in · {1} out", [money(o.this_year.income), money(o.this_year.expenses)]), o.this_year.profit < 0 ? "money-neg" : "")}
			</div>
			${todo.length ? `<div class="money-section money-attention"><h5>${__("Waiting for you")}</h5>
				${todo.map(([n, label, href]) => `<div class="money-row"><b style="width:60px">${n}</b><a class="grow" href="${href}">${label}</a></div>`).join("")}
			</div>` : ""}
			<div class="money-section">
				<div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">
					<button class="btn btn-xs btn-default" data-step="-1">&larr;</button>
					<h5 style="margin:0">${esc(monthLabel)}</h5>
					<button class="btn btn-xs btn-default" data-step="1">&rarr;</button>
				</div>
				<div class="money-cards" style="margin-bottom:0">
					${card(__("Income"), money(o.this_month.income))}
					${card(__("Expenses"), money(o.this_month.expenses))}
					${card(__("Profit"), money(o.this_month.profit), "", o.this_month.profit < 0 ? "money-neg" : "")}
				</div>
			</div>
			<div class="money-section"><h5 style="display:flex;justify-content:space-between">${__("Bank accounts and cards")}
					<a href="${register()}" style="font-weight:normal">${__("Open the registers")} &rarr;</a></h5>
				<div class="money-row money-muted"><span class="grow"></span><span class="amt">${__("Books")}</span><span class="amt money-hide-sm">${__("Bank")}</span><span class="amt money-hide-sm">${__("Difference")}</span></div>
				${o.banks.map((b) => `<div class="money-row"><span class="grow"><a href="${register(b.ledger)}" style="color:inherit">${esc(b.account)}</a>
						<div class="muted">${esc(b.category)}${b.unreconciled ? " · " + __("{0} lines to work", [b.unreconciled]) : ""}</div></span>
					<span class="amt">${money(b.books)}</span><span class="amt money-hide-sm">${money(b.bank)}</span>
					<span class="amt money-hide-sm ${Math.abs(b.difference) >= 0.01 ? "money-neg" : ""}">${Math.abs(b.difference) >= 0.01 ? money(b.difference) : "✓"}</span></div>`).join("")
					|| `<div class="money-muted">${__("No bank feeds assigned to this company yet.")}</div>`}
			</div>
			<div class="money-section"><h5>${__("Reports and lists")}</h5>
				<div class="money-links">${links.map(([label, note, href]) => `<div><a href="${href}">${label}</a>${note ? `<span class="money-muted">${note}</span>` : ""}</div>`).join("")}</div>
			</div>`);
		if (o.is_owner) agent_tools.home_switch(this.$body, "business", o.company);
		this.page.set_title(o.company);
		this.$body.find("[data-company]").on("change", (e) => { this.company = e.target.value; this.refresh(); });
		this.$body.find("[data-step]").on("click", (e) => {
			const d = new Date(y, m - 1 + Number(e.currentTarget.dataset.step), 1);
			this.month = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
			this.refresh();
		});
	}
}
