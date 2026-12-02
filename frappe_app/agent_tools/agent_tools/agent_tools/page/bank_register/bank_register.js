// Banking: the business's bank and card accounts, the way QuickBooks shows them. Pick an account
// across the top (the bank's balance next to the books'), then read its register: every entry in the
// books with its running balance, and every bank line the books don't account for yet. Click a row
// to read it as a transaction. Read only. The server side is agent_tools/banking.py.
//
// Route: /desk/bank-register[/<ledger account>]
frappe.pages["bank-register"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Banking"), single_column: true });
	wrapper.bank_register = new BankRegister(page);
};
frappe.pages["bank-register"].on_page_show = function (wrapper) {
	wrapper.bank_register && wrapper.bank_register.show();
};

const BR_PAGE = 200;

class BankRegister {
	constructor(page) {
		this.page = page;
		this.state = { company: null, ledger: null, preset: "90", from: null, to: null, status: "all", search: "" };
		this.accounts = [];
		this.rows = [];
		this.token = 0;
		this.$ = $(`<div class="bank-register"></div>`).appendTo(page.body);
		this.$accounts = $(`<div class="br-accounts" role="tablist"></div>`).appendTo(this.$);
		this.$head = $(`<div class="br-head"></div>`).appendTo(this.$);
		this.$table = $(`<div class="br-table-wrap"></div>`).appendTo(this.$);
		this.$more = $(`<div class="br-more"></div>`).appendTo(this.$);
		this.make_filters();

		page.set_secondary_action(__("Refresh"), () => this.load_accounts());
		page.add_menu_item(__("Business"), () => frappe.set_route("business"));
		page.add_menu_item(__("Books vs bank"), () => frappe.set_route("query-report", "Books vs Bank", { company: this.state.company }));
		page.add_menu_item(__("Bank reconciliation"), () => frappe.set_route("Form", "Bank Reconciliation Tool"));
		page.add_menu_item(__("Bank lines (list)"), () =>
			frappe.set_route("List", "Bank Transaction", { company: this.state.company, status: "Unreconciled" }));

		this.$accounts.on("click", ".br-account", (e) => this.pick(e.currentTarget.dataset.ledger));
		this.$head.on("click", "[data-status]", (e) => {
			this.fields.status.set_value(e.currentTarget.dataset.status);
		});
		this.$table.on("click", "tbody tr[data-vt]", (e) => {
			if ($(e.target).closest("a").length) return;
			const tr = e.currentTarget;
			frappe.set_route("transaction", tr.dataset.vt, tr.dataset.vn);
		});
		this.$more.on("click", "button", () => this.load_register(true));
	}

	make_filters() {
		const page = this.page;
		const reload = () => { if (!this.quiet) this.load_register(); };
		this.fields = {
			company: page.add_field({
				fieldtype: "Select", fieldname: "company", label: __("Company"), options: [],
				change: () => {
					if (this.quiet) return;
					this.state.company = this.fields.company.get_value();
					this.state.ledger = null;
					this.load_accounts();
				},
			}),
			search: page.add_field({
				fieldtype: "Data", fieldname: "search", label: __("Search"),
				placeholder: __("Payee, memo, category or amount"),
				change: frappe.utils.debounce(() => {
					this.state.search = this.fields.search.get_value() || "";
					reload();
				}, 300),
			}),
			preset: page.add_field({
				fieldtype: "Select", fieldname: "preset", label: __("Dates"), default: "90",
				options: [
					{ value: "30", label: __("Last 30 days") },
					{ value: "90", label: __("Last 90 days") },
					{ value: "month", label: __("This month") },
					{ value: "last_month", label: __("Last month") },
					{ value: "year", label: __("This year") },
					{ value: "last_year", label: __("Last year") },
					{ value: "all", label: __("All dates") },
					{ value: "custom", label: __("Custom") },
				],
				change: () => {
					if (this.quiet) return;
					this.state.preset = this.fields.preset.get_value();
					if (this.state.preset !== "custom") this.set_dates(...this.preset_dates(this.state.preset));
					reload();
				},
			}),
			from: page.add_field({
				fieldtype: "Date", fieldname: "from_date", label: __("From"),
				change: () => this.custom_dates(),
			}),
			to: page.add_field({
				fieldtype: "Date", fieldname: "to_date", label: __("To"),
				change: () => this.custom_dates(),
			}),
			status: page.add_field({
				fieldtype: "Select", fieldname: "status", label: __("Status"), default: "all",
				options: [
					{ value: "all", label: __("All") },
					{ value: "open", label: __("Not reconciled") },
					{ value: "books", label: __("In the books") },
					{ value: "bank", label: __("Bank lines not in the books") },
					...Object.entries(agent_tools.banking.STATUS).map(([value, s]) => ({ value, label: s[0] })),
				],
				change: () => {
					this.state.status = this.fields.status.get_value() || "all";
					reload();
				},
			}),
		};
		$(this.fields.company.wrapper).hide();
		this.set_dates(...this.preset_dates(this.state.preset));
	}

	preset_dates(preset) {
		const d = frappe.datetime;
		const today = d.get_today();
		const year = Number(today.slice(0, 4));
		switch (preset) {
			case "30": return [d.add_days(today, -30), null];
			case "90": return [d.add_days(today, -90), null];
			case "month": return [d.month_start(), d.month_end()];
			case "last_month": return [d.add_months(d.month_start(), -1), d.add_days(d.month_start(), -1)];
			case "year": return [`${year}-01-01`, `${year}-12-31`];
			case "last_year": return [`${year - 1}-01-01`, `${year - 1}-12-31`];
			default: return [null, null];
		}
	}

	set_dates(from, to) {
		this.quiet = true;
		this.state.from = from;
		this.state.to = to;
		this.fields.from.set_value(from || "");
		this.fields.to.set_value(to || "");
		// set_value settles asynchronously; its change events must not count as the person's own.
		setTimeout(() => { this.quiet = false; }, 50);
	}

	custom_dates() {
		if (this.quiet) return;
		const from = this.fields.from.get_value() || null;
		const to = this.fields.to.get_value() || null;
		if (from === this.state.from && to === this.state.to) return;
		this.state.from = from;
		this.state.to = to;
		this.quiet = true;
		this.state.preset = "custom";
		this.fields.preset.set_value("custom");
		setTimeout(() => { this.quiet = false; }, 50);
		this.load_register();
	}

	show() {
		const route = frappe.get_route();
		const ledger = route[1] ? decodeURIComponent(route[1]) : null;
		if (frappe.route_options && frappe.route_options.company) this.state.company = frappe.route_options.company;
		frappe.route_options = null;
		if (ledger && ledger !== this.state.ledger) this.state.ledger = ledger;
		this.load_accounts();
	}

	async load_accounts() {
		const r = (await frappe.call({ method: "agent_tools.banking.accounts", type: "GET", args: { company: this.state.company } })).message;
		this.state.company = r.company;
		this.currency = r.currency;
		this.accounts = r.accounts || [];
		this.quiet = true;
		this.fields.company.df.options = r.companies;
		this.fields.company.refresh();
		this.fields.company.set_value(r.company);
		$(this.fields.company.wrapper).toggle(r.companies.length > 1);
		setTimeout(() => { this.quiet = false; }, 50);
		if (!this.accounts.some((a) => a.ledger === this.state.ledger)) {
			// None picked yet, or the one picked isn't this company's: start on the first.
			this.state.ledger = this.accounts.length ? this.accounts[0].ledger : null;
		}
		this.render_accounts();
		this.load_register();
	}

	money(v, currency) {
		return format_currency(v || 0, currency || this.currency || "USD");
	}

	render_accounts() {
		const esc = frappe.utils.escape_html;
		if (!this.accounts.length) {
			this.$accounts.html(`<div class="br-empty">${__("No bank or card accounts in {0} yet. Connect a bank on the Business page, or add a Bank Account.", [esc(this.state.company || "")])}</div>`);
			return;
		}
		this.$accounts.html(this.accounts.map((a) => {
			const sub = [a.institution, a.mask ? `••${a.mask}` : null, __(a.kind)].filter(Boolean).join(" · ");
			const off = a.difference != null && Math.abs(a.difference) >= 0.01;
			return `<button type="button" role="tab" class="br-account ${a.ledger === this.state.ledger ? "active" : ""}"
					data-ledger="${esc(a.ledger)}" aria-selected="${a.ledger === this.state.ledger}">
				<div class="br-acc-top"><span class="br-acc-name" title="${esc(a.ledger)}">${esc(a.label)}</span>
					${a.to_review ? `<span class="indicator-pill no-indicator-dot orange" title="${esc(__("Bank lines to work"))}">${a.to_review}</span>` : ""}</div>
				<div class="br-acc-sub">${esc(sub)}</div>
				<div class="br-acc-bal"><span>${__("Bank balance")}</span><b>${a.bank == null ? "—" : this.money(a.bank, a.currency)}</b></div>
				<div class="br-acc-bal"><span>${a.kind === "Credit Card" ? __("Owed, per the books") : __("In the books")}</span><b>${this.money(a.books, a.currency)}</b></div>
				<div class="br-acc-foot ${off ? "br-off" : ""}">${a.bank == null ? __("No bank feed") : off ? __("Off by {0}", [this.money(a.difference, a.currency)]) : __("Books match the bank")}</div>
			</button>`;
		}).join(""));
		const $active = this.$accounts.find(".br-account.active");
		if ($active.length) $active[0].scrollIntoView({ block: "nearest", inline: "nearest" });
	}

	pick(ledger) {
		if (ledger === this.state.ledger) return;
		this.state.ledger = ledger;
		// Keep the account in the address, so Back from a transaction returns to it.
		const base = window.location.pathname.split("/bank-register")[0];
		window.history.replaceState(null, "", `${base}/bank-register/${encodeURIComponent(ledger)}`);
		this.render_accounts();
		this.load_register();
	}

	async load_register(append = false) {
		if (!this.state.ledger) {
			this.$head.empty();
			this.$table.empty();
			this.$more.empty();
			return;
		}
		const token = ++this.token;
		const args = {
			account: this.state.ledger, from_date: this.state.from, to_date: this.state.to,
			status: this.state.status, search: this.state.search, start: append ? this.rows.length : 0, limit: BR_PAGE,
		};
		if (!append) this.$table.addClass("br-loading");
		let r;
		try {
			r = (await frappe.call({ method: "agent_tools.banking.register_rows", type: "GET", args })).message;
		} finally {
			if (token === this.token) this.$table.removeClass("br-loading");
		}
		if (token !== this.token) return; // a newer request has the page
		this.data = r;
		this.rows = append ? this.rows.concat(r.rows) : r.rows;
		this.page.set_title(r.account.label);
		this.render_head();
		this.render_rows();
	}

	render_head() {
		const r = this.data;
		const cur = r.account.currency;
		const esc = frappe.utils.escape_html;
		const counts = r.counts || {};
		const all = Object.values(counts).reduce((a, b) => a + b, 0);
		const chip = (status, label, n, color) =>
			`<button type="button" class="br-chip ${this.state.status === status ? "active" : ""}" data-status="${status}">
				${color ? `<span class="indicator ${color}"></span>` : ""}${esc(label)} <b>${n}</b></button>`;
		const chips = [chip("all", __("All"), all)].concat(
			Object.entries(agent_tools.banking.STATUS).filter(([s]) => counts[s]).map(([s, v]) => chip(s, v[0], counts[s], v[1])));
		const range = r.from_date || r.to_date
			? `${r.from_date ? frappe.datetime.str_to_user(r.from_date) : "…"} – ${r.to_date ? frappe.datetime.str_to_user(r.to_date) : __("latest")}`
			: __("All dates");
		const owed = r.account.liability;
		this.$head.html(`
			<div class="br-summary">
				<div><div class="br-label">${owed ? __("Owed at the start") : __("Balance at the start")}</div><div class="br-figure">${this.money(r.opening, cur)}</div></div>
				<div class="br-arrow">&rarr;</div>
				<div><div class="br-label">${owed ? __("Owed at the end") : __("Balance at the end")}</div><div class="br-figure">${this.money(r.closing, cur)}</div></div>
				<div class="br-range">${esc(range)}${r.feed_start ? `<div>${__("Bank lines from {0}", [frappe.datetime.str_to_user(r.feed_start)])}</div>` : ""}</div>
			</div>
			<div class="br-chips">${chips.join("")}</div>`);
	}

	render_rows() {
		const r = this.data;
		const esc = frappe.utils.escape_html;
		const card = r.account.liability;
		const cur = r.account.currency;
		const amt = (v) => (v ? this.money(v, cur) : "");
		if (!this.rows.length) {
			const filtered = this.state.search || this.state.status !== "all";
			this.$table.html(`<div class="br-empty">${filtered ? __("Nothing matches these filters.") : __("No transactions in these dates.")}</div>`);
			this.$more.empty();
			return;
		}
		const body = this.rows.map((x) => {
			const payee = x.payee || (x.in_books ? "" : x.description) || "";
			const sub = [x.number ? `#${x.number}` : null].filter(Boolean).join(" · ");
			let category = esc(x.category || "");
			if (x.split) category = `<span class="br-split" title="${esc(x.split.join("\n"))}">${__("Split")} (${x.split.length})</span>`;
			if (!x.in_books && x.category) category = `<span class="br-clip" title="${esc(x.proposal_summary || "")}">${__("Proposed")}: ${esc(x.category)}</span>`;
			if (!x.in_books && !x.category && x.proposal_summary) category = `<span class="br-clip" title="${esc(x.proposal_summary)}">${esc(x.proposal_summary)}</span>`;
			const memo = x.memo || (x.status === "needs_person" ? x.reason : "") || "";
			return `<tr data-vt="${esc(x.voucher_type)}" data-vn="${esc(x.voucher_no)}" class="${x.in_books ? "" : "br-bank-only"}">
				<td class="br-date">${frappe.datetime.str_to_user(x.date)}<div class="br-sub">${esc(__(x.kind || ""))}</div></td>
				<td class="br-payee"><a href="${agent_tools.banking.route(x.voucher_type, x.voucher_no)}">${esc(payee) || `<span class="text-muted">${esc(x.voucher_no)}</span>`}</a>
					${sub ? `<div class="br-sub">${esc(sub)}</div>` : ""}</td>
				<td class="br-hide-sm br-cat">${category}</td>
				<td class="br-hide-md br-memo"><span class="br-clip" title="${esc(memo)}">${esc(memo)}</span></td>
				<td class="amt">${amt(x.spent)}</td>
				<td class="amt">${amt(x.received)}</td>
				<td class="amt br-hide-sm br-bal">${x.balance == null ? "" : this.money(x.balance, cur)}</td>
				<td class="br-status">${agent_tools.banking.pill(x.status)}</td>
			</tr>`;
		}).join("");
		this.$table.html(`<table class="br-table">
			<thead><tr>
				<th>${__("Date")}</th><th>${__("Payee")}</th>
				<th class="br-hide-sm">${__("Category")}</th><th class="br-hide-md">${__("Memo")}</th>
				<th class="amt">${card ? __("Charge") : __("Spent")}</th><th class="amt">${card ? __("Payment") : __("Received")}</th>
				<th class="amt br-hide-sm">${card ? __("Owed") : __("Balance")}</th><th>${__("Status")}</th>
			</tr></thead><tbody>${body}</tbody></table>`);
		this.$more.html(this.rows.length < r.total
			? `<span class="text-muted">${__("{0} of {1}", [this.rows.length, r.total])}</span> <button class="btn btn-default btn-sm">${__("Show more")}</button>`
			: `<span class="text-muted">${__("{0} transactions", [r.total])}</span>`);
	}
}
