// Money: personal finance, apart from the business books. Overview, an inbox of lines to categorize,
// and every transaction. The server side is agent_tools/money/api.py.
frappe.pages["money"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Money"), single_column: true });
	wrapper.money = new MoneyPage(page);
};
frappe.pages["money"].on_page_show = function (wrapper) {
	wrapper.money && wrapper.money.refresh();
};

const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
const money = (v) => format_currency(v || 0, "USD");
const day = (d) => (d ? frappe.datetime.str_to_user(d) : "");

class MoneyPage {
	constructor(page) {
		this.page = page;
		this.tab = "overview";
		this.month = frappe.datetime.get_today().slice(0, 7);
		this.filters = { month: this.month };
		this.$ = $(`<div class="money-page"></div>`).appendTo(page.body);
		this.$tabs = $(`<div class="money-tabs"></div>`).appendTo(this.$);
		this.$body = $(`<div></div>`).appendTo(this.$);
		for (const [key, label] of [["overview", __("Overview")], ["inbox", __("Inbox")], ["transactions", __("Transactions")]]) {
			$(`<button class="btn btn-sm btn-default" data-tab="${key}">${label}</button>`).appendTo(this.$tabs)
				.on("click", () => { this.tab = key; this.refresh(); });
		}
		// The business books are one click away, on the switch above the tabs.
		agent_tools.home_switch(this.$, "personal", frappe.defaults.get_user_default("company"));
		page.add_menu_item(__("What the accountant sees"), () => frappe.set_route("query-report", "Owner Activity"));
		page.set_secondary_action(__("Sync banks"), () =>
			frappe.call("agent_tools.plaid.sync_now").then(() => frappe.show_alert(__("Syncing; new lines land in the inbox"))));
		page.add_menu_item(__("Categories"), () => frappe.set_route("List", "Money Category"));
		page.add_menu_item(__("Accounts"), () => frappe.set_route("List", "Money Account"));
		page.add_menu_item(__("Bank connections"), () => frappe.set_route("List", "Bank Connection"));
		page.add_menu_item(__("Holdings"), () => frappe.set_route("query-report", "Holdings", { company: "Personal" }));
		page.add_menu_item(__("Upcoming payments"), () => frappe.set_route("query-report", "Upcoming Payments", { company: "Personal" }));
	}

	async refresh() {
		this.$tabs.find("button").each((_, b) => $(b).toggleClass("btn-primary", b.dataset.tab === this.tab).toggleClass("btn-default", b.dataset.tab !== this.tab));
		if (!this.categories) this.categories = (await frappe.call("agent_tools.money.api.categories")).message;
		this.$body.html(`<div class="money-muted">${__("Loading...")}</div>`);
		await this[this.tab]();
	}

	select(value, cls = "") {
		const groups = {};
		for (const c of this.categories) (groups[c.category_group || __("Other")] ||= []).push(c);
		const opts = Object.entries(groups).map(([g, cs]) =>
			`<optgroup label="${esc(g)}">${cs.map((c) => `<option value="${esc(c.name)}" ${c.name === value ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</optgroup>`).join("");
		return `<select class="form-control input-xs money-select ${cls}"><option value="">${__("Choose...")}</option>${opts}</select>`;
	}

	// -- overview ------------------------------------------------------------------------------
	async overview() {
		const o = (await frappe.call("agent_tools.money.api.overview", { month: this.month })).message;
		const card = (label, value, note) => `<div class="money-card"><div class="label">${label}</div><div class="value">${value}</div>${note ? `<div class="money-muted">${note}</div>` : ""}</div>`;
		const groups = {};
		for (const r of o.spending.filter((r) => r.kind !== "Income" && r.kind !== "Transfer")) {
			(groups[r.category_group || __("Other")] ||= []).push(r);
		}
		const biggest = Math.max(1, ...o.spending.map((r) => -r.amount));
		const spending = Object.entries(groups).map(([g, rows]) => {
			const total = -rows.reduce((s, r) => s + r.amount, 0);
			return `<div class="money-row"><b class="grow">${esc(g)}</b><span class="amt"><b>${money(total)}</b></span></div>` +
				rows.map((r) => `<div class="money-row" style="padding-left:14px"><div class="grow">${esc(r.category)}
					<div class="money-bar"><span style="width:${Math.max(2, (-r.amount / biggest) * 100)}%"></span></div></div>
					<span class="amt">${money(-r.amount)}</span></div>`).join("");
		}).join("") || `<div class="money-muted">${__("Nothing categorized this month yet.")}</div>`;
		const [y, m] = this.month.split("-").map(Number);
		const label = new Date(y, m - 1, 1).toLocaleString(undefined, { month: "long", year: "numeric" });
		const fix = { consent: __("Allow"), login: __("Sign in"), assign: __("Assign"), open: __("Open") };
		const banks = o.banks.length ? `<div class="money-section money-attention"><h5>${__("Banks that need you")}</h5>
			${o.banks.some((b) => b.action === "consent") ? `<p class="money-muted">${__("Optional, once per bank: Allow opens Plaid to approve sharing the extra data shown. It doesn't reconnect or re-import anything; balances and transactions sync either way. Skip any you don't need: Plaid bills these per bank.")}</p>` : ""}
			${o.banks.map((b) => `<div class="money-row"><b class="grow">${esc(b.bank)} <span class="muted">${esc(b.why)}</span></b>
				<button class="btn btn-xs btn-primary" data-bank="${esc(b.name)}" data-action="${b.action}">${fix[b.action]}</button></div>`).join("")}
		</div>` : "";
		this.$body.html(`
			${banks}
			<div class="money-cards">
				${card(__("Cash"), money(o.cash))}
				${card(__("Investments & retirement"), money(o.investments))}
				${card(__("Owed"), money(-o.debt), __("cards and loans"))}
			</div>
			<div class="money-section">
				<div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">
					<button class="btn btn-xs btn-default" data-step="-1">&larr;</button>
					<h5 style="margin:0">${esc(label)}</h5>
					<button class="btn btn-xs btn-default" data-step="1">&rarr;</button>
				</div>
				<div class="money-cards" style="margin-bottom:8px">
					${card(__("Spent"), money(o.spent))}
					${card(__("Income"), money(o.income))}
					${card(__("Still to review"), o.unreviewed_this_month, o.unreviewed_spent ? __("{0} of spending not counted yet", [money(o.unreviewed_spent)]) : "")}
				</div>
				${spending}
			</div>
			<div class="money-section"><h5>${__("Payments due in the next 30 days")} · ${money(o.bills_total)}</h5>
				${o.bills.map((b) => `<div class="money-row"><span style="width:90px">${day(b.due)}</span><span class="grow">${esc(b.account)}
					<span class="muted">${b.source === "Plaid" ? "" : esc(b.source || "")}</span></span><span class="amt">${money(b.amount)}</span></div>`).join("")
					|| `<div class="money-muted">${__("Nothing due.")}</div>`}
			</div>
			<div class="money-section"><h5>${__("Accounts")}</h5>
				${o.accounts.sort((a, b) => a.kind.localeCompare(b.kind) || Math.abs(b.balance) - Math.abs(a.balance)).map((a) =>
					`<div class="money-row"><span class="grow">${esc(a.institution)} ${esc(a.name)} <span class="muted">${esc(a.kind)}</span></span>
					<span class="amt ${a.balance > 0 ? "" : ""}">${money(a.balance)}</span></div>`).join("")}
			</div>`);
		this.$body.find("[data-bank]").on("click", (e) => {
			const { bank, action } = e.currentTarget.dataset;
			if (action === "assign" || action === "open") return frappe.set_route("Form", "Bank Connection", bank);
			agent_tools.connect_banks(bank, null, action === "consent" ? 1 : 0, () => {
				frappe.show_alert({ indicator: "green", message: __("Thanks. Reading payments and holdings now; this takes a minute.") });
				setTimeout(() => this.refresh(), 15000);
			});
		});
		this.$body.find("[data-step]").on("click", (e) => {
			const d = new Date(y, m - 1 + Number(e.currentTarget.dataset.step), 1);
			this.month = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
			this.refresh();
		});
		this.$tabs.find('[data-tab="inbox"]').text(o.inbox ? __("Inbox ({0})", [o.inbox]) : __("Inbox"));
	}

	// -- inbox ---------------------------------------------------------------------------------
	async inbox() {
		const rows = (await frappe.call("agent_tools.money.api.inbox")).message;
		this.$tabs.find('[data-tab="inbox"]').text(rows.length ? __("Inbox ({0})", [rows.length]) : __("Inbox"));
		if (!rows.length) {
			this.$body.html(`<div class="money-section">${__("Nothing to review. New lines arrive here after each bank sync.")}</div>`);
			return;
		}
		const groups = new Map();
		for (const r of rows) {
			// A transfer between the person's accounts groups apart from the payee's purchases: Plaid names a
			// round-up after the merchant it rounded up, and Apply to all mustn't call it a purchase.
			const key = (r.payee || r.description || "?") + (r.transfer_pair ? ` · ${__("between your accounts")}` : "");
			if (!groups.has(key)) groups.set(key, []);
			groups.get(key).push(r);
		}
		const suggested = rows.filter((r) => r.suggested_category);
		const $top = $(`<div style="display:flex;align-items:center;gap:10px;margin-bottom:12px">
			<span class="grow">${__("{0} lines from {1} payees", [rows.length, groups.size])}</span>
			<button class="btn btn-sm btn-primary" ${suggested.length ? "" : "disabled"}>${__("Accept all {0} suggestions", [suggested.length])}</button></div>`);
		// Accept all saves what each line's dropdown shows: a suggestion the person changed on the page
		// is their choice, not the suggestion.
		$top.find("button").on("click", async () => {
			const accept = [], chosen = {};
			for (const r of rows) {
				const cat = this.$body.find(`.money-row[data-name="${CSS.escape(r.name)}"] .row-cat`).val();
				if (cat && cat !== r.suggested_category) (chosen[cat] ||= []).push(r.name);
				else if (r.suggested_category) accept.push(r.name);
			}
			const call = (method, args) => frappe.call({ method: `agent_tools.money.api.${method}`, args, freeze: true, freeze_message: __("Accepting...") });
			for (const [category, names] of Object.entries(chosen)) await call("categorize", { names, category });
			if (accept.length) await call("accept", { names: accept });
			this.refresh();
		});
		this.$body.empty().append($top);
		for (const [payee, items] of [...groups.entries()].sort((a, b) => b[1].length - a[1].length)) {
			const common = items.every((r) => r.suggested_category === items[0].suggested_category) ? items[0].suggested_category : "";
			const total = items.reduce((s, r) => s + r.amount, 0);
			// One line: one dropdown, on the line. A second one in the head, read by its own Apply, saved
			// the head's choice when the person had changed the line's.
			const single = items.length === 1;
			const $g = $(`<div class="money-group"><div class="money-group-head">
				<b class="grow">${esc(payee)}</b><span class="money-muted money-hide-sm">${items.length} · ${money(total)}</span>
				${single ? "" : `${this.select(common, "group-cat")}
				<button class="btn btn-xs btn-default group-apply">${__("Apply to all {0}", [items.length])}</button>`}
			</div></div>`).appendTo(this.$body);
			$g.find(".group-cat").on("change", (e) => e.target.value && $g.find(".row-cat").val(e.target.value));  // what Apply to all saves
			$g.find(".group-apply").on("click", () => {
				const cat = $g.find(".group-cat").val();
				if (!cat) return frappe.show_alert({ message: __("Choose a category"), indicator: "orange" });
				this.run("categorize", { names: items.map((r) => r.name), category: cat });
			});
			for (const r of items) {
				const $r = $(`<div class="money-row" data-name="${esc(r.name)}">
					<span style="width:86px">${day(r.date)}</span>
					<span class="grow"><span class="money-hide-sm">${esc(r.account)}</span>
						${r.suggestion ? `<div class="muted">${esc(r.suggested_category)}: ${esc(r.suggestion)}</div>` : ""}</span>
					<span class="amt ${r.amount > 0 ? "money-pos" : ""}">${money(r.amount)}</span>
					${this.select(r.suggested_category, "row-cat")}
					<button class="btn btn-xs btn-default row-ok" title="${__("Use this category")}">${single ? __("Apply") : "&#10003;"}</button>
					<button class="btn btn-xs btn-default row-split">${__("Split")}</button>
				</div>`).appendTo($g);
				$r.find(".row-ok").on("click", () => {
					const cat = $r.find(".row-cat").val();
					if (!cat) return frappe.show_alert({ message: __("Choose a category"), indicator: "orange" });
					this.run("categorize", { names: [r.name], category: cat });
				});
				$r.find(".row-split").on("click", () => this.split(r));
			}
		}
	}

	async run(method, args, freeze_message) {
		await frappe.call({ method: `agent_tools.money.api.${method}`, args, freeze: true, freeze_message });
		this.refresh();
	}

	split(r) {
		const sign = r.amount < 0 ? -1 : 1;
		const whole = Math.abs(r.amount);
		const parts = (r.splits && r.splits.length ? r.splits.map((s) => ({ category: s.category, amount: Math.abs(s.amount), note: s.note }))
			: [{ category: r.suggested_category || r.category, amount: whole }, { category: "", amount: 0 }]);
		const d = new frappe.ui.Dialog({
			title: __("Split {0} · {1}", [esc(r.payee), money(r.amount)]),  // set_title uses .html()
			size: "large",
			fields: [
				{ fieldtype: "HTML", fieldname: "help", options: `<p class="money-muted">${__("One purchase, several categories: groceries and household supplies on one receipt. Enter each part as a positive amount; they must add up to {0}.", [money(whole)])}</p>` },
				{ fieldname: "parts", fieldtype: "Table", label: __("Parts"), cannot_add_rows: false, in_place_edit: true, data: parts,
				  fields: [
					{ fieldname: "category", fieldtype: "Link", options: "Money Category", label: __("Category"), in_list_view: 1, reqd: 1, columns: 4 },
					{ fieldname: "amount", fieldtype: "Currency", label: __("Amount"), in_list_view: 1, reqd: 1, columns: 2 },
					{ fieldname: "note", fieldtype: "Data", label: __("Note"), in_list_view: 1, columns: 4 },
				  ] },
			],
			primary_action_label: __("Save split"),
			primary_action: (v) => {
				const rows = (v.parts || []).filter((p) => p.category && p.amount);
				const sum = rows.reduce((s, p) => s + Number(p.amount), 0);
				if (Math.abs(sum - whole) > 0.005) {
					return frappe.msgprint(__("The parts add up to {0}, not {1}.", [money(sum), money(whole)]));
				}
				frappe.call({ method: "agent_tools.money.api.split", args: { name: r.name, splits: rows.map((p) => ({ category: p.category, amount: sign * p.amount, note: p.note })) } })
					.then(() => { d.hide(); this.refresh(); });
			},
		});
		d.show();
	}

	// -- transactions -------------------------------------------------------------------------
	async transactions() {
		const f = this.filters;
		const accounts = (await frappe.db.get_list("Money Account", { fields: ["name"], limit: 100, order_by: "name asc" })).map((a) => a.name);
		const rows = (await frappe.call("agent_tools.money.api.transactions", { month: f.month, account: f.account, category: f.category, search: f.search })).message;
		const $f = $(`<div class="money-filters">
			<input type="month" class="form-control input-sm" data-f="month" value="${esc(f.month || "")}">
			<select class="form-control input-sm" data-f="account"><option value="">${__("All accounts")}</option>
				${accounts.map((a) => `<option ${a === f.account ? "selected" : ""}>${esc(a)}</option>`).join("")}</select>
			${this.select(f.category || "", "").replace('data-f=""', "").replace("<select ", '<select data-f="category" ').replace(__("Choose..."), __("All categories"))}
			<input type="search" class="form-control input-sm" data-f="search" placeholder="${__("Payee")}" value="${esc(f.search || "")}">
		</div>`);
		$f.find("[data-f]").on("change", (e) => { f[e.currentTarget.dataset.f] = e.currentTarget.value || undefined; this.refresh(); });
		const total = rows.reduce((s, r) => s + r.amount, 0);
		const $list = $(`<div class="money-section"><div class="money-muted" style="margin-bottom:6px">${__("{0} transactions · {1}", [rows.length, money(total)])}</div></div>`);
		for (const r of rows) {
			const cat = r.splits && r.splits.length
				? `<span class="money-select" style="cursor:pointer" title="${__("Edit split")}">${r.splits.map((s) => `${esc(s.category)} ${money(Math.abs(s.amount))}`).join(" + ")}</span>`
				: this.select(r.category, "row-cat");
			const $r = $(`<div class="money-row">
				<span style="width:86px">${day(r.date)}</span>
				<span class="grow"><a href="/app/money-transaction/${encodeURIComponent(r.name)}">${esc(r.payee || r.description)}</a>
					<div class="muted">${esc(r.account)}${r.reviewed ? "" : " · " + __("not reviewed")}${r.transfer_pair ? " · " + __("transfer") : ""}</div></span>
				<span class="amt ${r.amount > 0 ? "money-pos" : ""}">${money(r.amount)}</span>
				${cat}
				<button class="btn btn-xs btn-default row-split">${__("Split")}</button>
			</div>`).appendTo($list);
			$r.find("select.row-cat").on("change", (e) => e.target.value && this.run("categorize", { names: [r.name], category: e.target.value }));
			$r.find(".row-split, span.money-select").on("click", () => this.split(r));
		}
		this.$body.empty().append($f, $list);
	}
}
