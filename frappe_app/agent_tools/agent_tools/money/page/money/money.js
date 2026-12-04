// Money: the owner's personal finance, as an app of its own. Desk's sidebar, dock and page head are
// hidden while it is on screen (body.money-app, money.css); the switch to the business books is in
// its own navigation. Sections are sub-routes: /desk/money/<section>. The server side is
// agent_tools/money/api.py: every read is GET, every write POST, all for the Personal Finance role.
(() => {
	frappe.pages["money"].on_page_load = function (wrapper) {
		const page = frappe.ui.make_app_page({
			parent: wrapper, title: __("Money"), single_column: true, hide_sidebar: true, hide_dock: true, hide_mobile_nav: true,
		});
		wrapper.money = new MoneyApp(wrapper, page);
		$(wrapper).on("hide", () => wrapper.money.leave());
	};
	frappe.pages["money"].on_page_show = function (wrapper) {
		wrapper.money && wrapper.money.show();
	};

	const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
	const money = (v) => format_currency(v || 0, "USD");
	const whole = (v) => format_currency(Math.round(v || 0), "USD", 0);
	const day = (d) => (d ? frappe.datetime.str_to_user(d) : "");
	const short_day = (d) => (d ? new Date(`${String(d).slice(0, 10)}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "");
	const long_day = (d) => new Date(`${String(d).slice(0, 10)}T00:00:00`).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
	const month_label = (ym) => { const [y, m] = ym.split("-").map(Number); return new Date(y, m - 1, 1).toLocaleString(undefined, { month: "long", year: "numeric" }); };
	const month_short = (ym) => { const [y, m] = ym.split("-").map(Number); return new Date(y, m - 1, 1).toLocaleString(undefined, { month: "short" }); };
	const shift_month = (ym, n) => { const [y, m] = ym.split("-").map(Number); const d = new Date(y, m - 1 + n, 1); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; };
	const month_range = (ym) => { const [y, m] = ym.split("-").map(Number); return [`${ym}-01`, `${ym}-${String(new Date(y, m, 0).getDate()).padStart(2, "0")}`]; };
	const clean = (args) => Object.fromEntries(Object.entries(args || {}).filter(([, v]) => v !== undefined && v !== null && v !== ""));
	const get = (method, args) => frappe.call({ method: `agent_tools.money.api.${method}`, args: clean(args), type: "GET" }).then((r) => r.message);
	const post = (method, args, freeze_message) =>
		frappe.call({ method: `agent_tools.money.api.${method}`, args, freeze: !!freeze_message, freeze_message }).then((r) => r.message);

	// Colours for categories in the donut: distinct in both themes.
	const PALETTE = ["#4f7cff", "#1fae7a", "#f2a516", "#e5484d", "#8e4ec6", "#12a5c7", "#f76b15", "#d6409f", "#46a758", "#8b8d98"];
	const KIND_LABEL = { Cash: __("Cash"), "Credit Card": __("Credit cards"), Loan: __("Loans"), Investment: __("Investments") };

	const ICONS = {
		overview: '<path d="M3 13h8V3H3zM13 21h8V11h-8zM3 21h8v-6H3zM13 3v6h8V3z"/>',
		transactions: '<path d="M4 6h16M4 12h16M4 18h10"/>',
		review: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
		spending: '<path d="M21.21 15.89A10 10 0 1 1 8 2.83"/><path d="M22 12A10 10 0 0 0 12 2v10z"/>',
		accounts: '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/>',
		bills: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
		investments: '<path d="M22 7 13.5 15.5 8.5 10.5 2 17"/><path d="M16 7h6v6"/>',
		categories: '<path d="M20.59 13.41 13.42 20.58a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><circle cx="7" cy="7" r="1"/>',
		edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
		budgets: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
		alert: '<path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><path d="M12 9v4M12 17h.01"/>',
		sync: '<path d="M21 12a9 9 0 0 1-15.5 6.2L3 16M3 12a9 9 0 0 1 15.5-6.2L21 8M21 3v5h-5M3 21v-5h5"/>',
		more: '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
		close: '<path d="M18 6 6 18M6 6l12 12"/>',
		back: '<path d="m15 18-6-6 6-6"/>',
		left: '<path d="m15 18-6-6 6-6"/>',
		right: '<path d="m9 18 6-6-6-6"/>',
		search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
		business: '<rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2"/>',
		logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
	};
	const icon = (name, size = 18) =>
		`<svg class="mny-icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;

	// The business page through the Agent Tools shell: from Money, a bare "business" route would keep
	// the Money shell and land on /desk/money/business.
	const to_business = () => frappe.set_route("agent-tools", "business");

	const SECTIONS = [
		["overview", __("Overview")],
		["transactions", __("Transactions")],
		["review", __("Review")],
		["spending", __("Spending")],
		["budgets", __("Budget")],  // not "budget": /desk/money/budget opens ERPNext's Budget list
		["accounts", __("Accounts")],
		["bills", __("Bills")],
		["investments", __("Investments")],
		["categories", __("Categories")],
	];
	const PHONE_TABS = ["overview", "transactions", "review", "spending"];

	class MoneyApp {
		constructor(wrapper, page) {
			this.wrapper = wrapper;
			this.page = page;
			this.month = frappe.datetime.get_today().slice(0, 7);
			this.filters = {};
			this.$app = $(`<div class="mny">
				<aside class="mny-side">
					<div class="mny-brand"><span class="mny-logo">${icon("spending", 16)}</span>${__("Money")}</div>
					<nav class="mny-nav">${SECTIONS.map(([key, label]) =>
						`<a href="/desk/money/${key}" data-section="${key}">${icon(key)}<span>${label}</span><b class="mny-count" hidden></b></a>`).join("")}</nav>
					<div class="mny-side-foot">
						<button class="mny-link" data-act="sync">${icon("sync")}<span>${__("Sync banks")}</span></button>
						<a class="mny-link" href="/desk/agent-tools/business" data-act="business">${icon("business")}<span>${__("Business")}</span></a>
						<button class="mny-link" data-act="logout">${icon("logout")}<span>${__("Log out")}</span></button>
					</div>
				</aside>
				<div class="mny-main">
					<header class="mny-top">
						<span class="mny-brand mny-phone">${__("Money")}</span>
						<h1 class="mny-title"></h1>
						<div class="mny-top-actions"></div>
						<button class="mny-icon-btn" data-act="search" title="${__("Search transactions")} (${frappe.utils.is_mac() ? "⌘K" : "Ctrl+K"})">${icon("search")}</button>
						<button class="mny-icon-btn mny-phone" data-act="sync" title="${__("Sync banks")}">${icon("sync")}</button>
					</header>
					<div class="mny-body"></div>
				</div>
				<nav class="mny-tabbar">${PHONE_TABS.map((key) => {
					const [, label] = SECTIONS.find(([k]) => k === key);
					return `<a href="/desk/money/${key}" data-section="${key}">${icon(key, 20)}<span>${label}</span><b class="mny-count" hidden></b></a>`;
				}).join("")}<a href="#" data-act="more">${icon("more", 20)}<span>${__("More")}</span></a></nav>
			</div>`).appendTo(page.body);
			this.$body = this.$app.find(".mny-body");
			this.$title = this.$app.find(".mny-title");
			this.$actions = this.$app.find(".mny-top-actions");
			this.$app.on("click", "a[data-section]", (e) => {
				if (e.metaKey || e.ctrlKey) return;
				e.preventDefault();
				this.go(e.currentTarget.dataset.section, null, e.currentTarget.dataset.sub);
			});
			this.$app.on("click", "[data-act]", (e) => {
				const act = e.currentTarget.dataset.act;
				if (act === "sync") {
					e.preventDefault();
					frappe.call("agent_tools.plaid.sync_now").then(() =>
						frappe.show_alert({ indicator: "green", message: __("Syncing your banks; new lines land in Review") }));
				} else if (act === "business") {
					e.preventDefault();
					this.ok_to_leave().then((ok) => ok && to_business());
				} else if (act === "logout") {
					this.ok_to_leave().then((ok) => ok && frappe.app.logout());
				} else if (act === "more") {
					e.preventDefault();
					this.more_sheet();
				} else if (act === "search") {
					this.search_sheet();
				}
			});
			this.sheet = new Sheet(this);
			// Desk's search (Ctrl/Cmd+K, Ctrl/Cmd+G) finds doctypes; on Money they search transactions
			// instead. Listened for before desk's own handler, and only while Money is on screen.
			this.on_key = (e) => {
				const key = (e.key || "").toLowerCase();
				if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && (key === "k" || key === "g")) {
					e.preventDefault();
					e.stopImmediatePropagation();
					if (!window.cur_dialog?.display) this.search_sheet();
				}
			};
			// Unsaved budget edits: the browser asks before a reload or closing the tab.
			this.on_unload = (e) => {
				if (this.unsaved && this.unsaved()) {
					e.preventDefault();
					e.returnValue = "";
				}
			};
		}

		// Before leaving a view with unsaved edits (the budget editor sets `this.unsaved`): ask.
		ok_to_leave() {
			const n = this.unsaved ? this.unsaved() : 0;
			if (!n) return Promise.resolve(true);
			return new Promise((resolve) => frappe.confirm(
				n === 1 ? __("You have 1 unsaved budget change. Leave without saving it?") : __("You have {0} unsaved budget changes. Leave without saving them?", [n]),
				() => { this.unsaved = null; resolve(true); }, () => resolve(false)));
		}

		show() {
			document.body.classList.add("money-app");
			window.removeEventListener("keydown", this.on_key, true);
			window.addEventListener("keydown", this.on_key, true);
			window.removeEventListener("beforeunload", this.on_unload);
			window.addEventListener("beforeunload", this.on_unload);
			const route = frappe.get_route();
			const section = SECTIONS.some(([k]) => k === route[1]) ? route[1] : "overview";
			this.render(section);
			if (!["overview", "review", "spending"].includes(section)) get("waiting").then((n) => this.set_count(n));
		}

		leave() {
			document.body.classList.remove("money-app");
			window.removeEventListener("keydown", this.on_key, true);
			window.removeEventListener("beforeunload", this.on_unload);
			$(document).off(".mny-month");
			this.unsaved = null;
			this.sheet.close();
		}

		// `sub`: a section's sub-route, as budgets/edit.
		async go(section, filters, sub) {
			if (!(await this.ok_to_leave())) return;
			if (filters) this.filters = filters;
			const route = frappe.get_route();
			if (route[1] === section && (route[2] || "") === (sub || "")) this.render(section);
			else frappe.set_route(...["money", section, sub].filter(Boolean));
		}

		async render(section) {
			this.section = section;
			this.unsaved = null;
			this.$app.find("[data-section]").removeClass("active").filter(`[data-section="${section}"]`).addClass("active");
			this.$title.text(SECTIONS.find(([k]) => k === section)[1]);
			this.$actions.empty();
			this.$body.attr("data-section", section).html(`<div class="mny-loading">${__("Loading...")}</div>`);
			if (!this.categories) this.categories = await get("categories");
			await this[`view_${section}`]();
			document.title = `${SECTIONS.find(([k]) => k === section)[1]} · ${__("Money")}`;
		}

		refresh() {
			this.render(this.section || "overview");
		}

		set_count(n) {
			this.$app.find('[data-section="review"] .mny-count').text(n || "").prop("hidden", !n);
		}

		// The arrows step a month; the label opens a year with its twelve months, to jump to any of them.
		month_picker(on_change) {
			const $p = $(`<div class="mny-month">
				<button class="mny-icon-btn" data-step="-1" title="${__("Previous month")}">${icon("left")}</button>
				<button class="mny-month-label" aria-haspopup="true" aria-expanded="false" title="${__("Jump to a month")}">${esc(month_label(this.month))}</button>
				<button class="mny-icon-btn" data-step="1" title="${__("Next month")}">${icon("right")}</button></div>`);
			const go = async (ym) => {
				close();
				if (ym === this.month || !(await this.ok_to_leave())) return;
				this.month = ym;
				on_change ? on_change() : this.refresh();
			};
			const today = frappe.datetime.get_today().slice(0, 7);
			let year = Number(this.month.slice(0, 4));
			const draw = ($pop) => {
				const names = Array.from({ length: 12 }, (_, i) => `${year}-${String(i + 1).padStart(2, "0")}`);
				$pop.html(`<div class="mny-month-year">
						<button class="mny-icon-btn" data-year="-1" title="${__("Previous year")}">${icon("left")}</button>
						<b>${year}</b>
						<button class="mny-icon-btn" data-year="1" title="${__("Next year")}">${icon("right")}</button></div>
					<div class="mny-month-grid">${names.map((ym) => `<button data-ym="${ym}"
						class="${ym === this.month ? "active" : ""} ${ym === today ? "today" : ""}">${esc(month_short(ym))}</button>`).join("")}</div>
					${this.month !== today ? `<button class="mny-month-today" data-ym="${today}">${__("This month")}</button>` : ""}`);
			};
			const close = () => {
				$p.find(".mny-month-pop").remove();
				$p.find(".mny-month-label").attr("aria-expanded", "false");
				$(document).off(".mny-month");
			};
			$p.on("click", ".mny-month-label", (e) => {
				e.stopPropagation();
				if ($p.find(".mny-month-pop").length) return close();
				year = Number(this.month.slice(0, 4));
				const $pop = $(`<div class="mny-month-pop" role="dialog"></div>`).appendTo($p);
				draw($pop);
				$(e.currentTarget).attr("aria-expanded", "true");
				$(document).off(".mny-month")
					.on("click.mny-month", (ev) => { if (!$p[0].contains(ev.target)) close(); })
					.on("keydown.mny-month", (ev) => { if (ev.key === "Escape") close(); });
			});
			$p.on("click", "[data-year]", (e) => {
				e.stopPropagation();
				year += Number(e.currentTarget.dataset.year);
				draw($p.find(".mny-month-pop"));
			});
			$p.on("click", "[data-ym]", (e) => { e.stopPropagation(); go(e.currentTarget.dataset.ym); });
			$p.on("click", "[data-step]", (e) => go(shift_month(this.month, Number(e.currentTarget.dataset.step))));
			return $p;
		}

		select(value, cls = "", empty = __("Choose category")) {
			const groups = {};
			for (const c of this.categories) (groups[c.category_group || __("Other")] ||= []).push(c);
			const opts = Object.entries(groups).map(([g, cs]) =>
				`<optgroup label="${esc(g)}">${cs.map((c) => `<option value="${esc(c.name)}" ${c.name === value ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</optgroup>`).join("");
			return `<select class="mny-select ${cls}"><option value="">${esc(empty)}</option>${opts}</select>`;
		}

		banks_banner(banks) {
			if (!banks || !banks.length) return "";
			const fix = { consent: __("Allow"), login: __("Sign in"), assign: __("Assign"), open: __("Open") };
			return `<section class="mny-card mny-attention"><h3>${__("Banks that need you")}</h3>
				${banks.some((b) => b.action === "consent") ? `<p class="mny-muted">${__("Optional, once per bank: Allow opens Plaid to approve sharing the extra data shown. It doesn't reconnect or re-import anything; balances and transactions sync either way. Skip any you don't need: Plaid bills these per bank.")}</p>` : ""}
				${banks.map((b, i) => `<div class="mny-row" ${i >= 3 ? "data-more-bank hidden" : ""}><div class="mny-grow"><b>${esc(b.bank)}</b><div class="mny-muted">${esc(b.why)}</div></div>
					<button class="mny-btn mny-btn-primary" data-bank="${esc(b.name)}" data-action="${b.action}">${fix[b.action]}</button></div>`).join("")}
				${banks.length > 3 ? `<button class="mny-chip" data-all-banks>${__("Show {0} more", [banks.length - 3])}</button>` : ""}
			</section>`;
		}

		bind_banks($el) {
			$el.find("[data-all-banks]").on("click", (e) => { $el.find("[data-more-bank]").prop("hidden", false); $(e.currentTarget).remove(); });
			$el.find("[data-bank]").on("click", (e) => {
				const { bank, action } = e.currentTarget.dataset;
				if (action === "assign" || action === "open") return this.logins_sheet(bank);
				agent_tools.connect_banks(bank, null, action === "consent" ? 1 : 0, () => {
					frappe.show_alert({ indicator: "green", message: __("Thanks. Reading payments and holdings now; this takes a minute.") });
					setTimeout(() => this.refresh(), 15000);
				});
			});
		}

		// A list of lines in the sheet: the transactions behind a figure or a category.
		async drill(title, subtitle, args) {
			this.sheet.open(title, subtitle);
			const got = await get("transactions", { ...args, with_total: 1, limit: 500 });
			const filters = { ...args };
			this.sheet.body(`<div class="mny-sheet-sum"><span>${__("{0} transactions", [got.count])}</span><b>${money(got.total)}</b></div>
				<div class="mny-list"></div>
				${got.count > got.rows.length ? `<p class="mny-muted">${__("Showing the latest {0}.", [got.rows.length])}</p>` : ""}
				<button class="mny-btn mny-sheet-all">${__("Open in Transactions")}</button>`);
			const $list = this.sheet.$body.find(".mny-list");
			this.tx_rows($list, got.rows, { part: !!(args.category || args.bucket), inline: false });
			this.sheet.$body.find(".mny-sheet-all").on("click", () => {
				this.sheet.close();
				this.go("transactions", filters);
			});
		}

		// Rows of transactions, grouped by day. Clicking one opens it in the sheet.
		tx_rows($list, rows, { part = false, inline = true, by_day = true } = {}) {
			if (!rows.length) {
				$list.html(`<div class="mny-empty">${__("No transactions.")}</div>`);
				return;
			}
			let last = null;
			for (const r of rows) {
				if (by_day && r.date !== last) {
					last = r.date;
					$list.append(`<div class="mny-day">${esc(long_day(r.date))}</div>`);
				}
				const amount = part ? r.part : r.amount;
				const split = r.splits && r.splits.length;
				const cat = split ? __("Split: {0}", [r.splits.map((s) => s.category).join(", ")])
					: r.category || (r.suggested_category ? __("Suggested: {0}", [r.suggested_category]) : __("Uncategorized"));
				const $r = $(`<div class="mny-tx ${r.reviewed ? "" : "mny-unreviewed"}" tabindex="0">
					<div class="mny-avatar">${esc((r.payee || r.description || "?").trim().charAt(0).toUpperCase())}</div>
					<div class="mny-grow">
						<div class="mny-tx-payee">${esc(r.payee || r.description)}</div>
						<div class="mny-muted">${esc(r.account)}${r.reviewed ? "" : ` · <span class="mny-flag">${__("to review")}</span>`}${r.transfer_pair ? " · " + __("transfer") : ""}${r.notes ? " · " + esc(r.notes) : ""}</div>
					</div>
					<div class="mny-tx-cat">${inline && !split ? this.select(r.category, "tx-cat", r.suggested_category ? __("Suggested: {0}", [r.suggested_category]) : __("Uncategorized")) : `<span class="mny-pill">${esc(cat)}</span>`}</div>
					<div class="mny-amt ${amount > 0 ? "mny-pos" : ""}">${money(amount)}${part && amount !== r.amount ? `<div class="mny-muted">${__("of {0}", [money(r.amount)])}</div>` : ""}</div>
				</div>`).appendTo($list);
				$r.find("select.tx-cat").on("click", (e) => e.stopPropagation()).on("change", async (e) => {
					if (!e.target.value) return;
					await post("categorize", { names: [r.name], category: e.target.value });
					r.category = e.target.value;
					r.reviewed = 1;
					$r.removeClass("mny-unreviewed").find(".mny-flag").remove();
					frappe.show_alert({ indicator: "green", message: __("{0}: {1}", [r.payee || __("Line"), e.target.value]) }, 2);
				});
				$r.on("click keydown", (e) => {
					if (e.type === "keydown" && e.key !== "Enter") return;
					this.detail(r);
				});
			}
		}

		// Lines the bank hasn't settled, above the recent ones: shown, counted nowhere, nothing to do
		// until they post (then they come back as ordinary lines to review).
		pending_rows($list, rows) {
			if (!rows.length) return;
			$list.find(".mny-empty").remove();
			$list.prepend(rows.map((r) => `<div class="mny-tx mny-pending" title="${__("The bank hasn't settled this yet. It counts once it posts.")}">
				<div class="mny-avatar">${esc((r.payee || r.description || "?").trim().charAt(0).toUpperCase())}</div>
				<div class="mny-grow">
					<div class="mny-tx-payee">${esc(r.payee || r.description)}</div>
					<div class="mny-muted">${esc(r.account)} · ${esc(day(r.date))}</div>
				</div>
				<div class="mny-tx-cat"><span class="mny-pill">${__("Pending")}</span></div>
				<div class="mny-amt ${r.amount > 0 ? "mny-pos" : ""}">${money(r.amount)}</div>
			</div>`).join(""));
		}

		// One transaction in the sheet: its category, split, note, and back to review.
		detail(r) {
			this.sheet.open(r.payee || r.description, `${day(r.date)} · ${r.account}`, true);
			const split = r.splits && r.splits.length;
			this.sheet.body(`<div class="mny-detail-amt ${r.amount > 0 ? "mny-pos" : ""}">${money(r.amount)}</div>
				<dl class="mny-dl">
					<dt>${__("Category")}</dt><dd>${split ? r.splits.map((s) => `<div>${esc(s.category)} <span class="mny-muted">${money(s.amount)}${s.note ? " · " + esc(s.note) : ""}</span></div>`).join("")
						: this.select(r.category || r.suggested_category, "detail-cat")}</dd>
					${r.suggestion && !r.reviewed ? `<dt>${__("Suggested")}</dt><dd>${esc(r.suggested_category)} <div class="mny-muted">${esc(r.suggestion)}</div></dd>` : ""}
					<dt>${__("Status")}</dt><dd>${r.reviewed ? __("Reviewed") : __("Waiting for review")}${r.transfer_pair ? " · " + __("between your accounts") : ""}${r.business_line ? " · " + __("matched to a business bank line") : ""}</dd>
					${r.description && r.description !== r.payee ? `<dt>${__("Bank description")}</dt><dd class="mny-muted">${esc(r.description)}</dd>` : ""}
					<dt>${__("Note")}</dt><dd><textarea class="mny-input detail-note" rows="2" placeholder="${__("Add a note")}">${esc(r.notes || "")}</textarea></dd>
				</dl>
				<div class="mny-actions">
					${split ? "" : `<button class="mny-btn mny-btn-primary detail-save">${__("Save category")}</button>`}
					<button class="mny-btn detail-split">${split ? __("Edit split") : __("Split")}</button>
					${r.reviewed ? `<button class="mny-btn detail-unreview">${__("Back to review")}</button>` : ""}
				</div>`);
			const $b = this.sheet.$body;
			$b.find(".detail-save").on("click", async () => {
				const cat = $b.find(".detail-cat").val();
				if (!cat) return frappe.show_alert({ message: __("Choose a category"), indicator: "orange" });
				await post("categorize", { names: [r.name], category: cat });
				this.sheet.close();
				this.refresh();
			});
			$b.find(".detail-note").on("change", (e) => post("set_note", { name: r.name, notes: e.target.value }).then(() => { r.notes = e.target.value; }));
			$b.find(".detail-split").on("click", () => this.split(r));
			$b.find(".detail-unreview").on("click", async () => {
				await post("unreview", { name: r.name });
				this.sheet.close();
				this.refresh();
			});
		}

		split(r) {
			const sign = r.amount < 0 ? -1 : 1;
			const total = Math.abs(r.amount);
			const parts = (r.splits && r.splits.length ? r.splits.map((s) => ({ category: s.category, amount: Math.abs(s.amount), note: s.note }))
				: [{ category: r.suggested_category || r.category, amount: total }, { category: "", amount: 0 }]);
			const d = new frappe.ui.Dialog({
				title: __("Split {0} · {1}", [esc(r.payee), money(r.amount)]),  // set_title uses .html()
				size: "large",
				fields: [
					{ fieldtype: "HTML", fieldname: "help", options: `<p class="text-muted">${__("One purchase, several categories: groceries and household supplies on one receipt. Enter each part as a positive amount; they must add up to {0}.", [money(total)])}</p>` },
					{ fieldname: "parts", fieldtype: "Table", label: __("Parts"), cannot_add_rows: false, in_place_edit: true, data: parts,
					  fields: [
						{ fieldname: "category", fieldtype: "Select", options: ["", ...this.categories.map((c) => c.name)], label: __("Category"), in_list_view: 1, reqd: 1, columns: 4 },
						{ fieldname: "amount", fieldtype: "Currency", label: __("Amount"), in_list_view: 1, reqd: 1, columns: 2,
						  onchange() { balance(true); } },
						{ fieldname: "note", fieldtype: "Data", label: __("Note"), in_list_view: 1, columns: 4 },
					  ] },
					{ fieldtype: "HTML", fieldname: "left" },
				],
				primary_action_label: __("Save split"),
				primary_action: (v) => {
					const rows = (v.parts || []).filter((p) => p.category && p.amount);
					const sum = rows.reduce((s, p) => s + Number(p.amount), 0);
					if (Math.abs(sum - total) > 0.005) {
						return frappe.msgprint(__("The parts add up to {0}, not {1}.", [money(sum), money(total)]));
					}
					post("split", { name: r.name, splits: rows.map((p) => ({ category: p.category, amount: sign * p.amount, note: p.note })) })
						.then(() => { d.hide(); this.sheet.close(); this.refresh(); });
				},
			});
			// Do the math: the part you didn't just type takes up the difference (the first part, or the
			// last when you typed in the first), so the parts always add up to the purchase.
			const cents = (x) => Math.round((Number(x) || 0) * 100) / 100;
			const grid = d.fields_dict.parts.grid;
			const show_left = () => {
				const left = cents(total - grid.get_data().reduce((s, p) => s + cents(p.amount), 0));
				d.fields_dict.left.$wrapper.html(Math.abs(left) < 0.005 ? ""
					: `<p class="${left < 0 ? "text-danger" : "text-muted"}">${left < 0
						? __("The parts are {0} over the purchase.", [money(-left)])
						: __("{0} left to assign.", [money(left)])}</p>`);
			};
			// The grid shares one df across rows and binds its change handler to whichever row built an
			// editor first, so `this.doc` in onchange can be the wrong row: find the edit by what moved.
			const seen = new Map();
			function balance(typed) {
				const rows = grid.get_data();
				const changed = typed ? rows.find((p) => seen.has(p) && seen.get(p) !== cents(p.amount)) : null;
				if (rows.length > 1) {
					const other = rows[0] === changed ? rows[rows.length - 1] : rows[0];
					const rest = rows.reduce((s, p) => s + (p === other ? 0 : cents(p.amount)), 0);
					other.amount = Math.max(0, cents(total - rest));
					const row = grid.grid_rows.find((gr) => gr.doc === other);
					if (row) row.refresh_field("amount");
				}
				seen.clear();
				rows.forEach((p) => seen.set(p, cents(p.amount)));
				show_left();
			}
			// Deleting or duplicating a part rebalances the first part.
			grid.wrapper.on("click", ".grid-remove-rows, .grid-remove-all-rows, .grid-duplicate-rows", () => setTimeout(() => balance(false), 50));
			d.show();
			grid.get_data().forEach((p) => seen.set(p, cents(p.amount)));
			show_left();
		}

		// Search lines by payee, description or note, from anywhere in Money (Ctrl/Cmd+K).
		search_sheet() {
			this.sheet.open(__("Search transactions"), "");
			this.sheet.body(`<label class="mny-search">${icon("search", 16)}<input type="search" class="mny-input mny-search-input"
				placeholder="${__("Payee, description or note")}" autocomplete="off"></label>
				<div class="mny-sheet-sum mny-search-sum"></div><div class="mny-list mny-search-list"></div>`);
			const $b = this.sheet.$body;
			const $in = $b.find(".mny-search-input");
			let timer, asked = "";
			const find = async () => {
				const q = $in.val().trim();
				asked = q;
				if (q.length < 2) { $b.find(".mny-search-sum").empty(); $b.find(".mny-search-list").empty(); return; }
				const got = await get("transactions", { search: q, limit: 30, with_total: 1 });
				if (q !== asked) return;
				const $list = $b.find(".mny-search-list").empty();
				$b.find(".mny-search-sum").html(`<span>${__("{0} transactions", [got.count])}</span>${got.count > got.rows.length
					? `<button class="mny-chip mny-search-all">${__("See all in Transactions")}</button>` : `<b>${money(got.total)}</b>`}`);
				this.tx_rows($list, got.rows, { inline: false });
			};
			$in.on("input", () => { clearTimeout(timer); timer = setTimeout(find, 250); });
			$in.on("keydown", (e) => {
				if (e.key === "Enter" && $in.val().trim()) { this.sheet.close(); this.go("transactions", { search: $in.val().trim() }); }
			});
			$b.on("click", ".mny-search-all", () => { const q = $in.val().trim(); this.sheet.close(); this.go("transactions", { search: q }); });
			$in.trigger("focus");
		}

		// Bank logins and where each of their accounts goes: personal Money, a company's books, a
		// company's balance only, or nowhere. `only`: one login. The form itself is under Advanced.
		async logins_sheet(only) {
			this.sheet.open(__("Bank logins"), __("Choose where each account goes"));
			const got = await get("bank_logins");
			const logins = got.logins.filter((c) => !only || c.name === only);
			const where = { money: __("Personal (Money)"), books: __("Business books"), balance: __("Business, balance only"), ignore: __("Ignore") };
			const status_note = (a) => ({
				Money: __("In Money"), Assigned: __("Imports into {0}", [a.ledger || a.company]), "Balance Only": __("{0}, balance only", [a.company]),
				Ignored: __("Ignored"), Unassigned: __("Not assigned: nothing imports yet"), "Not Shared": __("No longer shared by the bank"),
			}[a.status] || a.status);
			const companies = got.companies;
			this.sheet.body(logins.map((c) => `<section class="mny-login" data-login="${esc(c.name)}">
				<div class="mny-login-head"><b class="mny-grow">${esc(c.institution_name || c.name)}</b>
					<span class="mny-muted">${esc(c.status || "")}</span>
					<a href="#" class="mny-more-link" data-advanced="${esc(c.name)}">${__("Advanced")}</a></div>
				${c.accounts.filter((a) => a.status !== "Not Shared").map((a) => {
					const locked = a.status === "Money";
					const options = a.status === "Assigned" ? ["books", "money"] : locked ? [a.choice].filter(Boolean) : ["money", "books", "balance", "ignore"];
					return `<div class="mny-assign" data-row="${esc(a.name)}" data-status="${esc(a.status)}">
						<div class="mny-assign-what"><div class="mny-grow"><div>${esc(a.account_name)} ${a.mask ? `<span class="mny-muted">··${esc(a.mask)}</span>` : ""}</div>
							<div class="mny-muted">${esc(a.kind || a.account_type || "")} · ${esc(status_note(a))}${a.lines ? " · " + __("{0} lines in the books", [a.lines]) : ""}</div></div>
							<div class="mny-amt">${a.balance != null ? money(a.balance) : ""}</div></div>
						${locked ? (a.status === "Money" ? `<div class="mny-muted">${__("To move it out of Money, use Advanced.")}</div>` : "") : `<div class="mny-assign-do">
							<select class="mny-select" data-f="to"><option value="">${__("Where does it go?")}</option>
								${options.map((o) => `<option value="${o}" ${o === a.choice ? "selected" : ""}>${where[o]}</option>`).join("")}</select>
							<select class="mny-select" data-f="company" hidden>${companies.map((co) => `<option ${co.name === a.company ? "selected" : ""}>${esc(co.name)}</option>`).join("")}</select>
							<select class="mny-select" data-f="ledger" hidden></select>
							<input type="date" class="mny-input" data-f="import_from" hidden title="${__("Import lines from (empty: the company's default)")}" value="${esc(a.import_from || "")}">
							<button class="mny-btn mny-btn-primary" data-save>${__("Save")}</button></div>`}
					</div>`;
				}).join("")}
				${c.accounts.some((a) => a.status === "Not Shared") ? `<div class="mny-assign mny-muted">${__("{0} accounts the bank no longer shares", [c.accounts.filter((a) => a.status === "Not Shared").length])}</div>` : ""}
			</section>`).join("") || `<div class="mny-empty">${__("No bank logins.")}</div>`);
			const $b = this.sheet.$body;
			$b.find("[data-advanced]").on("click", (e) => {
				e.preventDefault();
				const name = e.currentTarget.dataset.advanced;
				this.sheet.close();
				frappe.set_route("Form", "Bank Connection", name);
			});
			$b.find(".mny-assign").each((_, el) => {
				const $r = $(el);
				const a = logins.flatMap((c) => c.accounts).find((x) => x.name === el.dataset.row);
				const show = () => {
					const to = $r.find('[data-f="to"]').val();
					const co = companies.find((x) => x.name === $r.find('[data-f="company"]').val());
					$r.find('[data-f="company"]').prop("hidden", !["books", "balance"].includes(to) || el.dataset.status === "Assigned");
					$r.find('[data-f="import_from"]').prop("hidden", to !== "books" || el.dataset.status === "Assigned");
					const $l = $r.find('[data-f="ledger"]').prop("hidden", to !== "books" || el.dataset.status === "Assigned");
					if (to === "books" && co) {
						const free = co.ledgers.filter((x) => !co.fed.includes(x) || x === a.ledger);
						$l.html(`<option value="">${__("New ledger account")}</option>${free.map((x) => `<option ${x === a.ledger ? "selected" : ""}>${esc(x)}</option>`).join("")}`);
					}
				};
				$r.on("change", '[data-f="to"], [data-f="company"]', show);
				show();
				$r.find("[data-save]").on("click", async () => {
					const v = (f) => $r.find(`[data-f="${f}"]`).val() || undefined;
					if (!v("to")) return frappe.show_alert({ message: __("Choose where it goes"), indicator: "orange" });
					if (el.dataset.status === "Assigned" && v("to") === "money") {
						const ok = await new Promise((resolve) => frappe.confirm(
							__("Move {0} to Money? Its {1} lines in the books are cancelled there and imported into Money.", [esc(a.account_name), a.lines]),
							() => resolve(true), () => resolve(false)));
						if (!ok) return;
					}
					const ledger = v("to") === "books" && el.dataset.status !== "Assigned" ? v("ledger") : a.ledger;
					await post("assign_account", { connection: $r.closest("[data-login]").data("login"), row: a.name, to: v("to"),
						company: ["books", "balance"].includes(v("to")) ? (el.dataset.status === "Assigned" ? a.company : v("company")) : undefined,
						ledger, import_from: v("to") === "books" ? v("import_from") : undefined }, __("Saving..."));
					frappe.show_alert({ indicator: "green", message: __("Saved. New lines arrive with the next sync.") });
					this.logins_sheet(only);
				});
			});
		}

		more_sheet() {
			this.sheet.open(__("More"), "");
			this.sheet.body(`<nav class="mny-more">${SECTIONS.filter(([k]) => !PHONE_TABS.includes(k)).map(([key, label]) =>
				`<a href="/desk/money/${key}" data-more="${key}">${icon(key)}<span>${label}</span></a>`).join("")}
				<a href="/desk/agent-tools/business" data-more="business">${icon("business")}<span>${__("Business books")}</span></a>
				<a href="#" data-more="logout">${icon("logout")}<span>${__("Log out")}</span></a></nav>`);
			this.sheet.$body.find("[data-more]").on("click", (e) => {
				e.preventDefault();
				const key = e.currentTarget.dataset.more;
				this.sheet.close();
				if (key === "business") to_business();
				else if (key === "logout") frappe.app.logout();
				else this.go(key);
			});
		}

		// -- overview ------------------------------------------------------------------------------
		async view_overview() {
			this.$actions.append(this.month_picker());
			const o = await get("overview", { month: this.month });
			this.set_count(o.inbox);
			const [start, end] = month_range(o.month);
			const period = { start, end };
			const spend = o.spending.filter((r) => r.kind !== "Income" && r.kind !== "Transfer" && !["Paid by Business", "Put into Business", "Business Expense"].includes(r.category))
				.map((r) => ({ ...r, value: -r.amount })).filter((r) => r.value > 0).sort((a, b) => b.value - a.value);
			const top = Math.max(o.income, o.spent, 1);
			const kinds = ["Cash", "Credit Card", "Loan", "Investment"];
			const by_kind = Object.fromEntries(kinds.map((k) => [k, o.accounts.filter((a) => a.kind === k)]));
			this.$body.html(`
				${this.banks_banner(o.banks)}
				<div class="mny-grid">
					<div class="mny-col">
						<section class="mny-card">
							<h3>${__("Cash flow")} <span class="mny-muted">${esc(month_label(o.month))}</span></h3>
							<div class="mny-flow">
								<button class="mny-figure" data-bucket="income"><span class="mny-label">${__("Income")}</span>
									<span class="mny-big mny-pos">${money(o.income)}</span>
									<span class="mny-bar"><i style="width:${(o.income / top) * 100}%" class="mny-bar-in"></i></span></button>
								<button class="mny-figure" data-bucket="spending"><span class="mny-label">${__("Spent")}</span>
									<span class="mny-big">${money(o.spent)}</span>
									<span class="mny-bar"><i style="width:${(Math.max(o.spent, 0) / top) * 100}%" class="mny-bar-out"></i></span></button>
								<div class="mny-figure mny-static"><span class="mny-label">${o.net >= 0 ? __("Left over") : __("Overspent")}</span>
									<span class="mny-big ${o.net >= 0 ? "mny-pos" : "mny-neg"}">${money(Math.abs(o.net))}</span>
									<span class="mny-muted">${o.income ? __("{0}% of income saved", [Math.round((o.net / o.income) * 100)]) : ""}</span></div>
							</div>
							<div class="mny-flow-notes">
								${o.refunds ? `<button class="mny-chip" data-bucket="refunds">${__("Spent is after {0} of refunds", [money(o.refunds)])}</button>` : ""}
								${o.business_in || o.business_out ? `<button class="mny-chip" data-bucket="business">${__("Business: {0} in, {1} out (not income or spending)", [money(o.business_in), money(o.business_out)])}</button>` : ""}
								${o.unreviewed_this_month ? `<button class="mny-chip mny-chip-warn" data-go="review">${__("{0} lines to review", [o.unreviewed_this_month])}${o.unreviewed_spent ? " · " + __("{0} not counted yet", [money(o.unreviewed_spent)]) : ""}</button>` : ""}
							</div>
						</section>
						<section class="mny-card">
							<h3>${__("Spending by category")} <span class="mny-muted">${o.budget.has_budget ? __("vs. budget") : ""}</span>
								<a href="/desk/money/budgets/edit" data-section="budgets" data-sub="edit" class="mny-more-link">${o.budget.has_budget ? __("Edit budget") : __("Set a budget")}</a></h3>
							<div class="mny-donut-wrap"></div>
						</section>
						<section class="mny-card">
							<h3>${__("Recent transactions")} <a href="/desk/money/transactions" data-section="transactions" class="mny-more-link">${__("See all")}</a></h3>
							<div class="mny-list mny-recent"></div>
						</section>
					</div>
					<div class="mny-col">
						<section class="mny-card">
							<h3>${__("Upcoming in 30 days")} <span class="mny-muted">${money(o.bills_total)}</span>
								<a href="/desk/money/bills" data-section="bills" class="mny-more-link">${__("All bills")}</a></h3>
							${this.bill_rows(o.bills.slice(0, 6)) || `<div class="mny-empty">${__("Nothing due.")}</div>`}
						</section>
						<section class="mny-card">
							<h3>${__("Accounts")} <a href="/desk/money/accounts" data-section="accounts" class="mny-more-link">${__("All accounts")}</a></h3>
							${kinds.filter((k) => by_kind[k].length).map((k) => `<a class="mny-row mny-row-link" href="/desk/money/accounts" data-section="accounts">
								<div class="mny-grow"><b>${KIND_LABEL[k]}</b><div class="mny-muted">${__("{0} accounts", [by_kind[k].length])}</div></div>
								<div class="mny-amt ${k === "Loan" || k === "Credit Card" ? "" : ""}">${money(by_kind[k].reduce((s, a) => s + (a.balance || 0), 0))}</div></a>`).join("")
								|| `<div class="mny-empty">${__("No accounts yet.")}</div>`}
						</section>
					</div>
				</div>`);
			this.bind_banks(this.$body);
			const pick = (category) => this.drill(category, month_label(o.month), { ...period, category });
			this.spending_card(this.$body.find(".mny-donut-wrap"), o.budget, spend, o.spent, pick);
			this.tx_rows(this.$body.find(".mny-recent"), o.recent, { inline: false, by_day: false });
			this.pending_rows(this.$body.find(".mny-recent"), o.pending || []);
			const titles = { income: __("Income"), spending: __("Spending"), refunds: __("Refunds"), business: __("Money between you and the business") };
			this.$body.find("[data-bucket]").on("click", (e) => {
				const b = e.currentTarget.dataset.bucket;
				this.drill(titles[b], month_label(o.month), { ...period, bucket: b });
			});
			this.$body.find("[data-go]").on("click", (e) => this.go(e.currentTarget.dataset.go));
		}

		bill_rows(bills) {
			return bills.map((b) => `<div class="mny-row">
				<div class="mny-date"><b>${new Date(`${b.due}T00:00:00`).getDate()}</b><span>${esc(new Date(`${b.due}T00:00:00`).toLocaleDateString(undefined, { month: "short" }))}</span></div>
				<div class="mny-grow"><div>${esc(b.name)}</div><div class="mny-muted">${esc(b.source || "")}${b.note ? " · " + esc(b.note) : ""}</div></div>
				<div class="mny-amt">${money(b.amount)}</div></div>`).join("");
		}

		// A donut of spending by category, with its legend. Clicking a slice or a row lists its lines.
		donut($el, rows, total, on_pick) {
			if (!rows.length) {
				$el.html(`<div class="mny-empty">${__("Nothing categorized this month yet.")}</div>`);
				return;
			}
			const sum = rows.reduce((s, r) => s + r.value, 0);
			const shown = rows.slice(0, 9);
			const rest = rows.slice(9);
			const slices = rest.length ? [...shown, { category: __("Everything else"), value: rest.reduce((s, r) => s + r.value, 0), others: rest }] : shown;
			let at = 0;
			const arcs = slices.map((r, i) => {
				const pct = (r.value / sum) * 100;
				const arc = `<circle class="mny-slice" data-i="${i}" r="15.915" cx="21" cy="21" fill="none" stroke="${PALETTE[i % PALETTE.length]}"
					stroke-width="6" stroke-dasharray="${Math.max(pct - 0.4, 0.2)} ${100 - Math.max(pct - 0.4, 0.2)}" stroke-dashoffset="${25 - at}"><title>${esc(r.category)}: ${money(r.value)}</title></circle>`;
				at += pct;
				return arc;
			}).join("");
			$el.html(`<div class="mny-donut">
				<svg viewBox="0 0 42 42" role="img" aria-label="${__("Spending by category")}">${arcs}
					<text x="21" y="20" class="mny-donut-label">${__("Spent")}</text>
					<text x="21" y="25" class="mny-donut-value">${esc(whole(sum))}</text></svg>
				<div class="mny-legend">${slices.map((r, i) => `<button class="mny-legend-row" data-i="${i}">
					<i style="background:${PALETTE[i % PALETTE.length]}"></i><span class="mny-grow">${esc(r.category)}</span>
					<span class="mny-muted">${Math.round((r.value / sum) * 100)}%</span><b>${money(r.value)}</b></button>`).join("")}</div>
			</div>`);
			const pick = (i) => {
				const r = slices[i];
				if (r.others) {
					// "Everything else": list its categories, each opening its own lines.
					const $more = $(`<div class="mny-legend mny-legend-more">${r.others.map((o) => `<button class="mny-legend-row" data-cat="${esc(o.category)}">
						<i></i><span class="mny-grow">${esc(o.category)}</span><b>${money(o.value)}</b></button>`).join("")}</div>`);
					$el.find(".mny-legend-more").remove();
					$el.append($more);
					$more.on("click", "[data-cat]", (e) => on_pick(e.currentTarget.dataset.cat));
					return;
				}
				on_pick(r.category);
			};
			$el.on("click", "[data-i]", (e) => pick(Number(e.currentTarget.dataset.i)));
			$el.on("mouseenter", "[data-i]", (e) => $el.find(`[data-i="${e.currentTarget.dataset.i}"]`).addClass("hover"));
			$el.on("mouseleave", "[data-i]", () => $el.find(".hover").removeClass("hover"));
		}

		// -- the budget, drawn ---------------------------------------------------------------------
		// A budget of $0 is a real budget, nothing allowed: any spending is over it. No budget (null) is
		// something else: the category's spending counts, with nothing to hold it against.

		// The spending widget (Overview's Spending by category, Spending's Where it went): budget and
		// spent together once the month has a budget, the spending donut until then.
		spending_card($el, b, spend, total, pick) {
			if (b.has_budget) return this.budget_card($el, b, pick);
			this.donut($el, spend, total, pick);
			$el.prepend(`<div class="mny-budget-cta"><span class="mny-grow">${__("No budget for {0} yet.", [esc(month_label(b.month))])}</span>
				<a href="/desk/money/budgets/edit" data-section="budgets" data-sub="edit" class="mny-btn">${icon("edit", 14)}${__("Set a budget")}</a></div>`);
		}

		// The month against its budget (overview().budget, api.budget): what's budgeted, spent and left,
		// and how far through the month it is. The bar's tick is where spending would be on pace.
		budget_summary(b) {
			const over = b.left < -0.005;
			const gone = b.days ? b.day / b.days : 1;
			const running = b.day > 0 && b.day < b.days;
			const used = b.budgeted ? b.spent / b.budgeted : b.spent > 0 ? 2 : 0;
			const verdict = over ? `<span class="mny-status mny-status-over">${icon("alert", 14)}${__("Over budget by {0}", [money(-b.left)])}</span>`
				: running && b.spent > b.budgeted * (gone + b.slack) ? `<span class="mny-status mny-status-ahead">${__("Spending ahead of pace")}</span>`
				: b.day === 0 ? `<span class="mny-status">${__("Not started")}</span>`
				: `<span class="mny-status mny-status-ok">${running ? __("On track overall") : __("Within budget overall")}</span>`;
			return `<div class="mny-budget-sum">
				<div class="mny-budget-figs">
					<div><span class="mny-label">${__("Budgeted")}</span><b>${money(b.budgeted)}</b></div>
					<div><span class="mny-label">${__("Spent")}</span><b>${money(b.spent)}</b></div>
					<div><span class="mny-label">${over ? __("Over") : __("Left")}</span><b class="${over ? "mny-neg" : "mny-pos"}">${money(Math.abs(b.left))}</b></div>
					<div><span class="mny-label">${__("Month")}</span><b>${b.day >= b.days ? __("Ended") : __("Day {0} of {1}", [b.day, b.days])}</b></div>
				</div>
				<div class="mny-budget-bar ${over ? "over" : ""}" role="img" aria-label="${esc(__("{0} of {1} spent", [money(b.spent), money(b.budgeted)]))}">
					<i style="width:${Math.min(used, 1) * 100}%"></i>
					${running ? `<span class="mny-pace" style="left:${gone * 100}%" title="${esc(__("Day {0} of {1}: on pace is {2}", [b.day, b.days, money(b.expected)]))}"></span>` : ""}
				</div>
				<div class="mny-budget-notes">${verdict}
					${b.over && !over ? `<span class="mny-status mny-status-over">${icon("alert", 14)}${b.over === 1 ? __("1 category over") : __("{0} categories over", [b.over])}</span>` : ""}
					<span class="mny-muted">${b.budgeted ? __("{0}% of the budget spent", [Math.round(used * 100)]) : ""}${running ? " · " + __("{0}% of the month gone", [Math.round(gone * 100)]) : ""}</span>
					${b.held ? `<span class="mny-muted">· ${b.held === 1 ? __("1 category held at $0") : __("{0} categories held at $0", [b.held])}</span>` : ""}
					${b.unbudgeted ? `<span class="mny-muted">· ${__("{0} spent with no budget", [money(b.unbudgeted)])}</span>` : ""}
				</div>
			</div>`;
		}

		// One category against its budget, in words: over says so, never by colour alone.
		budget_word(r, quiet = false) {
			const zero = r.budget === 0;
			return {
				over: `<span class="mny-status mny-status-over">${icon("alert", 13)}${zero ? __("Over by {0} · $0 allowed", [money(r.spent - r.budget)]) : __("Over by {0}", [money(r.spent - r.budget)])}</span>`,
				ahead: `<span class="mny-status mny-status-ahead">${__("Ahead of pace · {0} left", [money(r.left)])}</span>`,
				unbudgeted: `<span class="mny-status mny-status-free">${__("No budget")}</span>`,
				ok: `<span class="mny-status">${zero ? __("Held at $0") : __("{0} left", [money(r.left)])}</span>`,
				none: quiet ? `<span class="mny-status">${__("No budget")}</span>` : "",
			}[r.status] || "";
		}

		// A bar for one category: its budget in a light shade of its colour, what it spent in the full
		// shade, anything over the budget hatched past the end, and a tick where on pace would be. With
		// no budget, what it spent is a plain thin bar: nothing to measure it against.
		mini_bar(r, color) {
			if (r.budget == null) {
				return `<span class="mny-mini mny-mini-free" style="--c:${color}">${r.spent > 0 ? `<i class="mny-mini-spent" style="width:100%"></i>` : ""}</span>`;
			}
			const top = Math.max(r.budget, r.spent, 0.01);
			const within = Math.min(Math.max(r.spent, 0), r.budget);
			const extra = Math.max(r.spent - r.budget, 0);
			return `<span class="mny-mini" style="--c:${color}">
				${r.budget > 0 ? `<i class="mny-mini-budget" style="width:${(r.budget / top) * 100}%"></i><i class="mny-mini-spent" style="width:${(within / top) * 100}%"></i>` : ""}
				${extra > 0 ? `<i class="mny-mini-over" style="left:${(r.budget / top) * 100}%;width:${(extra / top) * 100}%"></i>` : ""}
				${r.expected != null && r.budget > 0 && r.expected > 0 && r.expected < r.budget ? `<span class="mny-mini-pace" style="left:${(r.expected / top) * 100}%"></span>` : ""}
			</span>`;
		}

		budget_card($el, b, on_pick) {
			$el.html(`${this.budget_summary(b)}<div class="mny-bdonut-wrap"></div>`);
			this.budget_donut($el.find(".mny-bdonut-wrap"), b, on_pick);
		}

		// The categories drawn in the donut and their colours, those over first, then the biggest budget: what budget_donut
		// and the budget editor share.
		budget_slices(b) {
			const rows = b.rows.map((r) => ({ ...r, value: Math.max(r.budget || 0, r.spent, 0) })).filter((r) => r.value > 0)
				.sort((x, y) => (y.status === "over") - (x.status === "over") || (y.budget || 0) - (x.budget || 0) || y.spent - x.spent);  // over first
			const many = rows.length > PALETTE.length;  // more than the colours: the smallest share one slice
			const shown = many ? rows.slice(0, 9) : rows;
			const rest = many ? rows.slice(9) : [];
			const colors = {};
			rows.forEach((r, i) => { colors[r.category] = many && i >= 9 ? PALETTE[9] : PALETTE[i]; });
			if (!rest.length) return { slices: shown, colors };
			const sum = (k) => rest.reduce((s, r) => s + Math.max(r[k] || 0, 0), 0);
			const budgeted = rest.filter((r) => r.budget != null);
			const other = { category: __("Everything else"), others: rest, spent: sum("spent"), value: sum("value"), expected: null,
				budget: budgeted.length ? budgeted.reduce((s, r) => s + r.budget, 0) : null,
				overs: rest.filter((r) => r.status === "over").length };
			other.left = other.budget == null ? null : other.budget - other.spent;
			other.status = other.budget == null ? "unbudgeted" : other.spent > other.budget + 0.005 ? "over" : "ok";
			return { slices: [...shown, other], colors };
		}

		// Budget and spending in one donut. Each category keeps its colour; its slice is as wide as its
		// budget (or what it spent, when more), drawn in a light shade, and what it spent fills the slice
		// from the start in the full shade. Spending past the budget runs on, hatched, with a red arc
		// outside the ring and "Over by" in the legend; a $0 budget is all hatched. Spending with no
		// budget is a thin arc: counted, with nothing to measure it against.
		budget_donut($el, b, on_pick) {
			const { slices } = this.budget_slices(b);
			if (!slices.length) {
				$el.html(`<div class="mny-empty">${b.held ? __("Nothing spent: every budget held.") : __("Nothing budgeted or spent this month yet.")}</div>`);
				return;
			}
			const sum = slices.reduce((s, r) => s + r.value, 0);
			const hatch = `mny-hatch-${(this.hatches = (this.hatches || 0) + 1)}`;
			const arc = (cls, from, len, r = 15.915, color = "") => len > 0.05
				? `<circle class="${cls}" r="${r}" cx="21" cy="21" pathLength="100" fill="none" ${color ? `stroke="${color}"` : ""}
					stroke-dasharray="${len} ${100 - len}" stroke-dashoffset="${25 - from}"></circle>` : "";
			let at = 0;
			const arcs = slices.map((r, i) => {
				const color = PALETTE[i % PALETTE.length];
				const seg = (r.value / sum) * 100;
				const scale = (seg - Math.min(0.5, seg * 0.25)) / r.value;  // a gap between slices
				const s_len = Math.min(Math.max(r.spent, 0), r.value) * scale;
				let g;
				if (r.budget == null) {
					g = arc("mny-arc mny-arc-free", at, s_len, 15.915, color);
				} else {
					const b_len = Math.min(r.budget, r.value) * scale;
					const over = Math.max(s_len - b_len, 0);
					g = arc("mny-arc mny-arc-budget", at, b_len, 15.915, color) + arc("mny-arc", at, Math.min(s_len, b_len), 15.915, color)
						+ (over ? arc("mny-arc", at + b_len, over, 15.915, color) + arc("mny-arc mny-arc-hatch", at + b_len, over, 15.915, `url(#${hatch})`)
							+ arc("mny-arc-mark", at + b_len, over, 19.7) : "");
				}
				const tip = r.budget == null ? __("{0}: {1}, no budget", [r.category, money(r.spent)]) : __("{0}: {1} of {2}", [r.category, money(r.spent), money(r.budget)]);
				at += seg;
				return `<g class="mny-bslice" data-i="${i}"><title>${esc(tip)}</title>${g}</g>`;
			}).join("");
			const over = b.left < -0.005;
			const free = slices.some((r) => r.budget == null);
			$el.html(`<div class="mny-donut mny-bdonut">
				<svg viewBox="0 0 42 42" role="img" aria-label="${esc(__("Budget and spending by category"))}">
					<defs><pattern id="${hatch}" patternUnits="userSpaceOnUse" width="1.3" height="1.3" patternTransform="rotate(45)">
						<rect class="mny-hatch-line" width="0.55" height="1.3"></rect></pattern></defs>
					${arcs}
					<text x="21" y="18.6" class="mny-donut-label">${__("Spent")}</text>
					<text x="21" y="23.4" class="mny-donut-value">${esc(whole(b.spent))}</text>
					<text x="21" y="27.4" class="mny-donut-label ${over ? "mny-donut-over" : ""}">${esc(over ? __("{0} over", [whole(-b.left)]) : __("of {0}", [whole(b.budgeted)]))}</text></svg>
				<div class="mny-legend">${slices.map((r, i) => {
					const color = PALETTE[i % PALETTE.length];
					return `<button class="mny-legend-row mny-brow ${r.status === "over" ? "is-over" : ""}" data-i="${i}">
						<i class="mny-swatch" style="--c:${color}"></i>
						<span class="mny-grow">
							<span class="mny-brow-top"><span class="mny-brow-name">${esc(r.category)}</span>
								<span class="mny-brow-amt"><b>${money(r.spent)}</b>${r.budget != null ? ` <span class="mny-muted">${__("of {0}", [whole(r.budget)])}</span>` : ""}</span></span>
							${this.mini_bar(r, color)}
							<span class="mny-brow-foot">${r.others && r.overs ? `<span class="mny-status mny-status-over">${icon("alert", 13)}${__("{0} over", [r.overs])}</span>`
								: this.budget_word(r)}</span>
						</span></button>`;
				}).join("")}</div>
				<div class="mny-key"><span><i class="mny-key-budget"></i>${__("Budget")}</span><span><i class="mny-key-spent"></i>${__("Spent")}</span>
					<span><i class="mny-key-over"></i>${__("Over budget")}</span>${free ? `<span><i class="mny-key-free"></i>${__("No budget")}</span>` : ""}
					${b.day > 0 && b.day < b.days ? `<span><i class="mny-key-pace"></i>${__("On pace today")}</span>` : ""}</div>
			</div>`);
			$el.off("click mouseenter mouseleave");
			$el.on("click", "[data-i]", (e) => {
				const r = slices[Number(e.currentTarget.dataset.i)];
				if (!r.others) return on_pick(r.category);
				const $more = $(`<div class="mny-legend mny-legend-more">${r.others.map((o) => `<button class="mny-legend-row" data-cat="${esc(o.category)}">
					<i></i><span class="mny-grow">${esc(o.category)}</span>${o.status === "over" ? this.budget_word(o) : ""}
					<b>${money(o.spent)}</b>${o.budget != null ? `<span class="mny-muted">${__("of {0}", [whole(o.budget)])}</span>` : ""}</button>`).join("")}</div>`);
				$el.find(".mny-legend-more").remove();
				$el.find(".mny-bdonut").append($more);
				$more.on("click", "[data-cat]", (ev) => { ev.stopPropagation(); on_pick(ev.currentTarget.dataset.cat); });
			});
			$el.on("mouseenter", "[data-i]", (e) => $el.find(`[data-i="${e.currentTarget.dataset.i}"]`).addClass("hover"));
			$el.on("mouseleave", "[data-i]", () => $el.find(".hover").removeClass("hover"));
		}

		// -- review (the inbox) --------------------------------------------------------------------
		async view_review() {
			const rows = await get("inbox");
			this.set_count(rows.length);
			if (!rows.length) {
				this.$body.html(`<section class="mny-card mny-empty-state"><h3>${__("All caught up")}</h3>
					<p class="mny-muted">${__("Nothing to review. New lines arrive here after each bank sync.")}</p></section>`);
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
			const $top = $(`<div class="mny-review-top"><span class="mny-grow"></span><button class="mny-btn mny-btn-primary"></button></div>`);
			const show_top = () => {
				const suggested = rows.filter((r) => r.suggested_category).length;
				$top.find(".mny-grow").text(__("{0} lines from {1} payees", [rows.length, groups.size]));
				$top.find("button").prop("disabled", !suggested).text(__("Accept all {0} suggestions", [suggested]));
			};
			show_top();
			// Accept all saves what each line's dropdown shows: a suggestion the person changed on the page
			// is their choice, not the suggestion.
			$top.find("button").on("click", async () => {
				const accept = [], chosen = {};
				for (const r of rows) {
					const cat = this.$body.find(`.mny-review-row[data-name="${CSS.escape(r.name)}"] .row-cat`).val();
					if (cat && cat !== r.suggested_category) (chosen[cat] ||= []).push(r.name);
					else if (r.suggested_category) accept.push(r.name);
				}
				for (const [category, names] of Object.entries(chosen)) await post("categorize", { names, category }, __("Accepting..."));
				if (accept.length) await post("accept", { names: accept }, __("Accepting..."));
				this.refresh();
			});
			this.$body.empty().append($top);
			for (const [payee, items] of [...groups.entries()].sort((a, b) => b[1].length - a[1].length)) {
				const common = items.every((r) => r.suggested_category === items[0].suggested_category) ? items[0].suggested_category : "";
				const total = items.reduce((s, r) => s + r.amount, 0);
				// One line: one dropdown, on the line. A second one in the head, read by its own Apply, saved
				// the head's choice when the person had changed the line's.
				const single = items.length === 1;
				const $g = $(`<section class="mny-card mny-group"><div class="mny-group-head">
					<div class="mny-avatar">${esc(payee.charAt(0).toUpperCase())}</div>
					<div class="mny-grow"><b>${esc(payee)}</b><div class="mny-muted">${items.length === 1 ? __("1 line") : __("{0} lines", [items.length])} · ${money(total)}</div></div>
					${single ? "" : `<div class="mny-group-apply">${this.select(common, "group-cat")}
					<button class="mny-btn group-apply">${__("Apply to all {0}", [items.length])}</button></div>`}
				</div></section>`).appendTo(this.$body);
				$g.find(".group-cat").on("change", (e) => e.target.value && $g.find(".row-cat").val(e.target.value));  // what Apply to all saves
				$g.find(".group-apply").on("click", () => {
					const cat = $g.find(".group-cat").val();
					if (!cat) return frappe.show_alert({ message: __("Choose a category"), indicator: "orange" });
					this.run("categorize", { names: items.map((r) => r.name), category: cat });
				});
				for (const r of items) {
					const $r = $(`<div class="mny-review-row" data-name="${esc(r.name)}">
						<div class="mny-review-what">
							<span class="mny-muted">${esc(short_day(r.date))}</span>
							<span class="mny-grow"><span class="mny-hide-sm">${esc(r.account)}</span>
								${r.suggestion ? `<div class="mny-muted">${esc(r.suggested_category)}: ${esc(r.suggestion)}</div>` : ""}</span>
							<span class="mny-amt ${r.amount > 0 ? "mny-pos" : ""}">${money(r.amount)}</span>
						</div>
						<div class="mny-review-do">
							${this.select(r.suggested_category, "row-cat")}
							<button class="mny-btn row-ok" title="${__("Use this category")}">${single ? __("Apply") : "&#10003;"}</button>
							<button class="mny-btn row-split">${__("Split")}</button>
						</div>
					</div>`).appendTo($g);
					// One line done: take it off the page where it is. Reloading the list re-sorted the groups
					// (largest first), so the payee's other lines jumped to the bottom and looked applied too.
					$r.find(".row-ok").on("click", async () => {
						const cat = $r.find(".row-cat").val();
						if (!cat) return frappe.show_alert({ message: __("Choose a category"), indicator: "orange" });
						await post("categorize", { names: [r.name], category: cat }, __("Saving..."));
						rows.splice(rows.indexOf(r), 1);
						items.splice(items.indexOf(r), 1);
						$r.remove();
						if (!rows.length) return this.refresh();
						if (!items.length) {
							$g.remove();
							groups.delete(payee);
						} else {
							$g.find(".mny-group-head .mny-muted").text(`${items.length === 1 ? __("1 line") : __("{0} lines", [items.length])} · ${money(items.reduce((s, x) => s + x.amount, 0))}`);
							$g.find(".group-apply").text(__("Apply to all {0}", [items.length]));
							if (items.length === 1) $g.find(".mny-group-apply").remove();
						}
						this.set_count(rows.length);
						show_top();
						frappe.show_alert({ indicator: "green", message: __("{0}: {1}", [r.payee || __("Line"), cat]) }, 2);
					});
					$r.find(".row-split").on("click", () => this.split(r));
				}
			}
		}

		async run(method, args) {
			await post(method, args, __("Saving..."));
			this.refresh();
		}

		// -- transactions --------------------------------------------------------------------------
		async view_transactions() {
			const f = this.filters;
			if (!this.accounts) this.accounts = await get("money_accounts");
			const this_month = frappe.datetime.get_today().slice(0, 7);
			const ranges = [["", __("Any time")], ["this", __("This month")], ["last", __("Last month")], ["90", __("Last 90 days")], ["custom", __("Custom dates")]];
			const range = f.range || (f.start || f.end ? "custom" : "");
			const $f = $(`<div class="mny-filters">
				<label class="mny-search">${icon("search", 16)}<input type="search" class="mny-input" data-f="search" placeholder="${__("Search payee, description or note")}" value="${esc(f.search || "")}"></label>
				<select class="mny-select" data-f="range">${ranges.map(([k, l]) => `<option value="${k}" ${k === range ? "selected" : ""}>${l}</option>`).join("")}</select>
				<span class="mny-custom" ${range === "custom" ? "" : "hidden"}>
					<input type="date" class="mny-input" data-f="start" value="${esc(f.start || "")}" aria-label="${__("From")}">
					<input type="date" class="mny-input" data-f="end" value="${esc(f.end || "")}" aria-label="${__("To")}"></span>
				<select class="mny-select" data-f="account"><option value="">${__("All accounts")}</option>
					${this.accounts.map((a) => `<option value="${esc(a.name)}" ${a.name === f.account ? "selected" : ""}>${esc(a.name)}</option>`).join("")}</select>
				${this.select(f.category || "", "", __("All categories")).replace("<select ", '<select data-f="category" ')}
				<select class="mny-select" data-f="status">
					${[["", __("All")], ["review", __("To review")], ["reviewed", __("Reviewed")]].map(([k, l]) => `<option value="${k}" ${k === (f.status || "") ? "selected" : ""}>${l}</option>`).join("")}</select>
				<span class="mny-amount-range"><input type="number" min="0" step="0.01" class="mny-input" data-f="min_amount" placeholder="${__("Min $")}" value="${esc(f.min_amount || "")}">
					<input type="number" min="0" step="0.01" class="mny-input" data-f="max_amount" placeholder="${__("Max $")}" value="${esc(f.max_amount || "")}"></span>
				${f.bucket ? `<button class="mny-chip" data-clear="bucket">${esc({ income: __("Income"), spending: __("Spending"), refunds: __("Refunds"), business: __("Business") }[f.bucket] || f.bucket)} &times;</button>` : ""}
			</div>`);
			const $sum = $(`<div class="mny-sheet-sum"></div>`);
			const $list = $(`<section class="mny-card mny-list mny-tx-list"></section>`);
			const $more = $(`<button class="mny-btn mny-load-more" hidden>${__("Load more")}</button>`);
			this.$body.empty().append($f, $sum, $list, $more);
			const args = () => {
				const a = { search: f.search, account: f.account, category: f.category, status: f.status, bucket: f.bucket,
					min_amount: f.min_amount, max_amount: f.max_amount, start: f.start, end: f.end };
				if (f.range === "this") [a.start, a.end] = month_range(this_month);
				else if (f.range === "last") [a.start, a.end] = month_range(shift_month(this_month, -1));
				else if (f.range === "90") [a.start, a.end] = [frappe.datetime.add_days(frappe.datetime.get_today(), -90), frappe.datetime.get_today()];
				else if (f.range !== "custom" && !f.start && !f.end) a.start = a.end = undefined;
				return a;
			};
			let offset = 0;
			const PAGE = 100;
			const load = async (reset) => {
				if (reset) { offset = 0; $list.html(`<div class="mny-loading">${__("Loading...")}</div>`); }
				const got = await get("transactions", { ...args(), with_total: 1, limit: PAGE, offset });
				if (reset) $list.empty();
				$sum.html(`<span>${__("{0} transactions", [got.count])}</span><b>${money(got.total)}</b>`);
				this.tx_rows($list, got.rows, { part: !!(f.category || f.bucket), inline: true });
				offset += got.rows.length;
				$more.prop("hidden", offset >= got.count);
			};
			$more.on("click", () => load(false));
			let timer;
			$f.on("input change", "[data-f]", (e) => {
				const key = e.currentTarget.dataset.f;
				f[key] = e.currentTarget.value || undefined;
				if (key === "range") {
					$f.find(".mny-custom").prop("hidden", f.range !== "custom");
					if (f.range !== "custom") f.start = f.end = undefined;
				}
				clearTimeout(timer);
				timer = setTimeout(() => load(true), e.type === "input" && e.currentTarget.type !== "date" ? 300 : 0);
			});
			$f.on("click", "[data-clear]", (e) => { delete f[e.currentTarget.dataset.clear]; this.refresh(); });
			await load(true);
		}

		// -- spending ------------------------------------------------------------------------------
		async view_spending() {
			this.$actions.append(this.month_picker());
			const [trend, o] = await Promise.all([get("trend", { months: 6, month: this.month }), get("overview", { month: this.month })]);
			this.set_count(o.inbox);
			const [start, end] = month_range(this.month);
			const top = Math.max(1, ...trend.map((m) => Math.max(m.income, m.spent)));
			const groups = {};
			for (const r of o.spending.filter((r) => r.kind !== "Income" && r.kind !== "Transfer" && !["Paid by Business", "Put into Business", "Business Expense"].includes(r.category))) {
				(groups[r.category_group || __("Other")] ||= []).push(r);
			}
			// Each category's average over the five months before this one, to compare against.
			const before = trend.slice(0, -1);
			const avg = (cat) => before.length ? before.reduce((s, m) => s + (m.categories[cat] || 0), 0) / before.length : 0;
			const budgets = Object.fromEntries(o.budget.rows.filter((r) => r.budget != null).map((r) => [r.category, r.budget]));
			const spend = o.spending.filter((r) => -r.amount > 0 && groups[r.category_group || __("Other")]?.includes(r))
				.map((r) => ({ ...r, value: -r.amount })).sort((a, b) => b.value - a.value);
			this.$body.html(`
				<section class="mny-card">
					<h3>${__("Income and spending, last 6 months")}</h3>
					<div class="mny-trend">${trend.map((m) => `<button class="mny-trend-month ${m.month === this.month ? "active" : ""}" data-month="${m.month}">
						<div class="mny-trend-bars"><i class="mny-bar-in" style="height:${(m.income / top) * 100}%" title="${__("Income")} ${money(m.income)}"></i>
							<i class="mny-bar-out" style="height:${(Math.max(m.spent, 0) / top) * 100}%" title="${__("Spent")} ${money(m.spent)}"></i></div>
						<span>${esc(month_short(m.month))}</span><span class="mny-muted">${esc(whole(m.spent))}</span></button>`).join("")}</div>
					<div class="mny-legend-inline"><span><i class="mny-bar-in"></i>${__("Income")}</span><span><i class="mny-bar-out"></i>${__("Spent")}</span></div>
				</section>
				<div class="mny-grid">
					<div class="mny-col"><section class="mny-card"><h3>${__("Where it went")} <span class="mny-muted">${esc(month_label(this.month))}</span>
							<a href="/desk/money/budgets/edit" data-section="budgets" data-sub="edit" class="mny-more-link">${o.budget.has_budget ? __("Edit budget") : __("Set a budget")}</a></h3>
						<div class="mny-donut-wrap"></div></section></div>
					<div class="mny-col"><section class="mny-card"><h3>${__("By category")}
						<a href="/desk/money/categories" data-section="categories" class="mny-more-link">${__("Edit categories")}</a></h3>
						<div class="mny-cat-table">${Object.entries(groups).map(([g, rows]) => {
							const total = -rows.reduce((s, r) => s + r.amount, 0);
							return `<div class="mny-cat-group"><b class="mny-grow">${esc(g)}</b><b class="mny-amt">${money(total)}</b></div>` +
								rows.sort((a, b) => a.amount - b.amount).map((r) => {
									const a = avg(r.category);
									const diff = a ? Math.round(((-r.amount - a) / a) * 100) : null;
									return `<button class="mny-cat-row" data-cat="${esc(r.category)}"><span class="mny-grow">${esc(r.category)}</span>
										${diff !== null && Math.abs(diff) >= 10 ? `<span class="mny-delta ${diff > 0 ? "up" : "down"}" title="${__("vs. the average of the months before")}">${diff > 0 ? "+" : ""}${diff}%</span>` : ""}
										<span class="mny-amt">${money(-r.amount)}${r.category in budgets ? `<div class="mny-muted">${__("of {0}", [whole(budgets[r.category])])}</div>` : ""}</span></button>`;
								}).join("");
						}).join("") || `<div class="mny-empty">${__("Nothing categorized this month yet.")}</div>`}</div>
					</section></div>
				</div>`);
			const pick = (category) => this.drill(category, month_label(this.month), { start, end, category });
			this.spending_card(this.$body.find(".mny-donut-wrap"), o.budget, spend, o.spent, pick);
			this.$body.find("[data-cat]").on("click", (e) => {
				const category = e.currentTarget.dataset.cat;
				this.drill(category, month_label(this.month), { start, end, category });
			});
			this.$body.find("[data-month]").on("click", (e) => { this.month = e.currentTarget.dataset.month; this.refresh(); });
		}

		// -- budget --------------------------------------------------------------------------------
		// Each spending category's amount for the month. /desk/money/budgets shows them; Edit budget
		// (budgets/edit, also from the spending widget and each row's pencil) turns every amount into a
		// field, with Save and Cancel in a bar that stays on screen. An amount holds from its month on
		// until it's changed (api.set_budget), so one made in December carries into January. $0 is
		// nothing allowed; an empty field is no budget. Leaving with unsaved changes asks first.
		async view_budgets() {
			const editing = frappe.get_route()[2] === "edit";
			const b = await get("budget", { month: this.month });
			const [start, end] = month_range(b.month);
			const label = month_label(b.month);
			this.$actions.append(this.month_picker());
			if (!editing) {
				$(`<button class="mny-btn mny-btn-primary">${icon("edit", 15)}${__("Edit budget")}</button>`).appendTo(this.$actions)
					.on("click", () => this.go("budgets", null, "edit"));
			}
			const { colors } = this.budget_slices(b);
			const groups = {};
			for (const r of b.rows) (groups[r.category_group || __("Other")] ||= []).push(r);
			const past = (r) => b.history_months.map((m, i) => `${month_short(m)} ${whole(r.history[i])}`).join(" · ");
			const n = b.history_months.length;
			const note = (r) => [r.suggested != null ? __("typical {0}", [whole(r.suggested)]) : __("no typical month"),
				r.since && r.since !== b.month ? __("set in {0}", [esc(month_label(r.since))]) : ""].filter(Boolean).join(" · ");
			const row = (r) => `<div class="mny-budget-row" data-cat="${esc(r.category)}">
				<div class="mny-grow">
					<div class="mny-brow-top"><button class="mny-plain" data-drill="${esc(r.category)}">${esc(r.category)}</button>
						<span class="mny-brow-amt"><b>${money(r.spent)}</b> <span class="mny-muted">${__("spent")}</span></span></div>
					${this.mini_bar(r, colors[r.category] || PALETTE[9])}
					<div class="mny-brow-foot">${this.budget_word(r, true)}<span class="mny-muted" title="${esc(past(r))}">${note(r)}</span></div>
				</div>
				${editing ? `<div class="mny-budget-edit">
					<label class="mny-budget-input"><span>$</span><input type="number" min="0" step="1" inputmode="decimal" class="mny-input"
						aria-label="${esc(__("Budget for {0}", [r.category]))}" placeholder="${esc(__("No budget"))}"
						value="${r.budget == null ? "" : r.budget}" data-orig="${r.budget == null ? "" : r.budget}"></label>
					${r.suggested != null ? `<button class="mny-plain mny-typical" data-typical="${r.suggested}">${__("Use typical {0}", [whole(r.suggested)])}</button>` : ""}
				</div>` : `<button class="mny-budget-amt ${r.budget == null ? "is-none" : ""}" data-edit-cat="${esc(r.category)}"
					title="${esc(__("Edit the budget for {0}", [r.category]))}"><span>${r.budget == null ? __("No budget") : money(r.budget)}</span>${icon("edit", 14)}</button>`}
			</div>`;
			this.$body.html(`
				${editing ? `<section class="mny-card mny-edit-intro">
					<h3>${icon("edit", 16)}${__("Editing the budget for {0}", [esc(label)])}</h3>
					<p class="mny-muted">${__("Type what each category may spend in a month. <b>$0 means nothing allowed</b>: any spending shows as over. Leave a field <b>empty for no budget</b>. Amounts hold from {0} on until you change them.", [esc(label)])}</p>
					<div class="mny-actions"><button class="mny-btn" data-fill>${__("Fill empty with typical")}</button>
						<button class="mny-btn" data-zero>${__("Set empty to $0")}</button></div>
				</section>` : `<div class="mny-grid">
					<div class="mny-col"><section class="mny-card"><h3>${__("This month")} <span class="mny-muted">${esc(label)}</span></h3>
						<div class="mny-donut-wrap"></div></section></div>
					<div class="mny-col"><section class="mny-card"><h3>${__("How the budget works")}</h3>
						<p class="mny-muted">${__("Each category gets what it may spend in a month. An amount holds from its month on until you change it, so next month starts from this one.")}</p>
						<p class="mny-muted">${__("$0 means nothing allowed: any spending shows as over. No budget means the category isn't held to an amount, though its spending still uses up the month's total.")}</p>
						<p class="mny-muted">${__("Spent counts accounts on budget and split parts, like the rest of Money. Bills and funds come in lumps, so only day-to-day spending is checked against the pace of the month. Typical is the median of the last {0} months.", [n])}</p>
						<button class="mny-btn mny-btn-primary" data-start-edit>${icon("edit", 15)}${__("Edit budget")}</button></section></div>
				</div>`}
				${Object.entries(groups).map(([g, rows]) => `<section class="mny-card mny-budget-group"><h3>${esc(g)}
					<span class="mny-amt-head mny-muted" data-group-sum></span></h3>${rows.map(row).join("")}</section>`).join("")}
				${editing ? `<div class="mny-editbar" role="region" aria-label="${esc(__("Save the budget"))}">
					<span class="mny-grow" data-dirty>${__("No changes yet")}</span>
					<button class="mny-btn" data-cancel>${__("Cancel")}</button>
					<button class="mny-btn mny-btn-primary" data-save disabled>${__("Save budget")}</button></div>` : ""}`);
			const drill = (category) => this.drill(category, label, { start, end, category });
			this.$body.find("[data-drill]").on("click", (e) => drill(e.currentTarget.dataset.drill));
			const sums = () => this.$body.find(".mny-budget-group").each((_, el) => {
				const rows = b.rows.filter((r) => el.contains(this.$body.find(`[data-cat="${CSS.escape(r.category)}"]`)[0]));
				const values = editing ? $(el).find(".mny-budget-input input").toArray().map((x) => x.value).filter((v) => v !== "").map(Number)
					: rows.filter((r) => r.budget != null).map((r) => r.budget);
				$(el).find("[data-group-sum]").text(values.length ? __("{0} budgeted", [whole(values.reduce((s, v) => s + v, 0))]) : "");
			});
			sums();
			if (!editing) {
				this.budget_card(this.$body.find(".mny-donut-wrap"), b, drill);
				this.$body.find("[data-start-edit]").on("click", () => this.go("budgets", null, "edit"));
				this.$body.find("[data-edit-cat]").on("click", (e) => {
					this.focus_budget = e.currentTarget.dataset.editCat;
					this.go("budgets", null, "edit");
				});
				return;
			}
			const $inputs = this.$body.find(".mny-budget-input input");
			const $save = this.$body.find("[data-save]");
			const norm = (v) => (v === "" || v == null ? null : Number(v));
			const changed = () => $inputs.toArray().filter((el) => norm(el.value) !== norm(el.dataset.orig));
			const dirty = () => {
				const k = changed().length;
				$inputs.each((_, el) => $(el).closest(".mny-budget-row").toggleClass("is-changed", norm(el.value) !== norm(el.dataset.orig)));
				$save.prop("disabled", !k).text(k > 1 ? __("Save {0} changes", [k]) : k ? __("Save 1 change") : __("Save budget"));
				this.$body.find("[data-dirty]").text(k ? (k === 1 ? __("1 unsaved change") : __("{0} unsaved changes", [k])) : __("No changes yet"));
				sums();
			};
			this.unsaved = () => changed().length;
			$inputs.on("input", dirty);
			this.$body.find("[data-typical]").on("click", (e) => {
				$(e.currentTarget).closest(".mny-budget-row").find("input").val(e.currentTarget.dataset.typical).trigger("focus");
				dirty();
			});
			this.$body.find("[data-fill]").on("click", () => {
				$inputs.each((_, el) => {
					const t = $(el).closest(".mny-budget-row").find("[data-typical]").data("typical");
					if (el.value === "" && t != null) el.value = t;
				});
				dirty();
			});
			this.$body.find("[data-zero]").on("click", () => {
				$inputs.each((_, el) => { if (el.value === "") el.value = 0; });
				dirty();
			});
			this.$body.find("[data-cancel]").on("click", () => this.go("budgets"));
			$save.on("click", async () => {
				const bad = changed().find((el) => el.value !== "" && !(Number(el.value) >= 0));
				if (bad) {
					bad.focus();
					return frappe.show_alert({ indicator: "orange", message: __("A budget is $0 or more; leave it empty for no budget") });
				}
				const amounts = Object.fromEntries(changed().map((el) => [el.closest("[data-cat]").dataset.cat, norm(el.value)]));
				await post("set_budget", { month: b.month, amounts }, __("Saving..."));
				this.unsaved = null;
				frappe.show_alert({ indicator: "green", message: __("Budget saved: it holds from {0} on", [label]) });
				this.go("budgets");
			});
			const focus = this.focus_budget && $inputs.filter((_, el) => el.closest("[data-cat]").dataset.cat === this.focus_budget)[0];
			this.focus_budget = null;
			if (focus) {
				focus.scrollIntoView({ block: "center" });
				focus.focus();
				focus.select();
			}
		}

		// -- accounts ------------------------------------------------------------------------------
		async view_accounts() {
			$(`<button class="mny-btn">${__("Bank logins")}</button>`).appendTo(this.$actions).on("click", () => this.logins_sheet());
			const a = await get("accounts");
			const ago = (t) => (t ? frappe.datetime.prettyDate(t) : "");
			this.$body.html(`${this.banks_banner(a.banks)}
				${a.groups.map((g) => `<section class="mny-card">
					<h3>${KIND_LABEL[g.kind] || esc(g.kind)} <span class="mny-amt-head">${money(g.total)}</span></h3>
					${g.accounts.map((x) => {
						const util = g.kind === "Credit Card" && x.credit_limit ? Math.min(100, (Math.abs(x.balance) / x.credit_limit) * 100) : null;
						const extra = g.kind === "Credit Card"
							? [x.credit_limit ? __("{0} limit", [whole(x.credit_limit)]) : "", x.payment && x.due ? __("{0} due {1}", [money(x.payment), short_day(x.due)]) : ""]
							: g.kind === "Loan"
								? [x.interest_rate ? `${x.interest_rate}%` : "", x.payment && x.due ? __("{0} due {1}", [money(x.payment), short_day(x.due)]) : ""]
								: [x.available && g.kind === "Cash" && x.available !== Math.abs(x.balance) ? __("{0} available", [money(x.available)]) : ""];
						return `<div class="mny-row ${x.money_account ? "mny-row-link" : ""}" ${x.money_account ? `data-account="${esc(x.money_account)}"` : ""}>
							<div class="mny-avatar">${esc((x.institution || x.name || "?").charAt(0).toUpperCase())}</div>
							<div class="mny-grow"><div>${esc(x.name)} ${x.mask ? `<span class="mny-muted">··${esc(x.mask)}</span>` : ""}</div>
								<div class="mny-muted">${esc(x.institution || "")}${x.as_of ? " · " + __("updated {0}", [ago(x.as_of)]) : ""}${extra.filter(Boolean).map((e) => " · " + esc(e)).join("")}</div>
								${util !== null ? `<span class="mny-bar mny-bar-thin"><i class="${util > 30 ? "mny-bar-out" : "mny-bar-in"}" style="width:${util}%"></i></span>` : ""}</div>
							<div class="mny-amt">${money(x.balance)}</div></div>`;
					}).join("")}
				</section>`).join("") || `<section class="mny-card mny-empty-state"><h3>${__("No accounts yet")}</h3>
					<p class="mny-muted">${__("Connect a bank and mark its accounts as personal (Money) to see them here.")}</p></section>`}`);
			this.bind_banks(this.$body);
			this.$body.find("[data-account]").on("click", (e) => this.go("transactions", { account: e.currentTarget.dataset.account }));
		}

		// -- bills ---------------------------------------------------------------------------------
		async view_bills() {
			const b = await get("bills", { days: 45 });
			this.$body.html(`<section class="mny-card">
				<h3>${__("Due in the next {0} days", [b.days])} <span class="mny-amt-head">${money(b.total)}</span></h3>
				<p class="mny-muted">${__("Cards and loans as your banks report them; a loan shows what actually leaves your account each month, escrow included. Monthly bills are the ones you've paid in each of the last months.")}</p>
				${this.bill_rows(b.bills) || `<div class="mny-empty">${__("Nothing due.")}</div>`}
			</section>`);
		}

		// -- investments ---------------------------------------------------------------------------
		// Every investment account with the balance its bank reports (what the overview counts), and
		// beneath it the positions Plaid shared, when it shared any.
		async view_investments() {
			const h = await get("holdings");
			const pct = (v) => (v == null ? "" : `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`);
			const ago = (t) => (t ? frappe.datetime.prettyDate(t) : "");
			const position = (x) => `<div class="mny-holding"><span class="mny-grow"><b>${esc(x.ticker || "")}</b> <span class="mny-muted">${esc(x.security)}</span></span>
				<span class="mny-hide-sm">${x.quantity != null ? esc(format_number(x.quantity, null, 3)) : ""}</span>
				<span class="mny-hide-sm">${x.price != null ? money(x.price) : ""}</span><span>${money(x.value)}</span>
				<span class="mny-hide-sm">${(x.share || 0).toFixed(1)}%</span>
				<span class="${(x.gain || 0) >= 0 ? "mny-pos" : "mny-neg"}">${x.gain != null ? money(x.gain) : ""}</span></div>`;
			const positions = (a) => {
				if (!a.holdings.length) {
					return a.needs_consent
						? `<div class="mny-row"><div class="mny-grow mny-muted">${__("Positions need your OK for Plaid to share {0}'s holdings. Balances sync either way.", [esc(a.institution || "")])}</div>
							<button class="mny-btn mny-btn-primary" data-bank="${esc(a.connection)}" data-action="consent">${__("Allow")}</button></div>`
						: `<p class="mny-muted mny-inv-none">${__("{0} hasn't shared positions for this account yet; the balance above is what it reports.", [esc(a.institution || __("The bank"))])}</p>`;
				}
				const other = a.other >= 1
					? `<div class="mny-holding"><span class="mny-grow mny-muted">${__("Cash and other")}</span><span class="mny-hide-sm"></span><span class="mny-hide-sm"></span>
						<span>${money(a.other)}</span><span class="mny-hide-sm"></span><span></span></div>`
					: a.other <= -1 ? `<p class="mny-muted mny-inv-none">${__("Positions add up to {0}: prices read at a different time than the balance.", [money(a.held)])}</p>` : "";
				return `<div class="mny-holdings">
					<div class="mny-holding mny-holding-head"><span class="mny-grow">${__("Security")}</span><span class="mny-hide-sm">${__("Quantity")}</span>
						<span class="mny-hide-sm">${__("Price")}</span><span>${__("Value")}</span><span class="mny-hide-sm">${__("Share")}</span><span>${__("Gain")}</span></div>
					${a.holdings.map(position).join("")}${other}</div>`;
			};
			this.$body.html(h.accounts.length ? `<div class="mny-stats">
					<div class="mny-stat"><span class="mny-label">${__("Total value")}</span><span class="mny-big">${money(h.total)}</span>
						<span class="mny-muted">${__("{0} accounts", [h.accounts.length])}</span></div>
					${h.cost_basis ? `<div class="mny-stat"><span class="mny-label">${__("Gain")}</span><span class="mny-big ${h.gain >= 0 ? "mny-pos" : "mny-neg"}">${money(h.gain)}</span>
						<span class="mny-muted">${pct((h.gain / h.cost_basis) * 100)} ${__("on positions with a cost basis")}</span></div>` : ""}
				</div>
				${h.accounts.map((a) => `<section class="mny-card">
					<div class="mny-row mny-inv-head"><div class="mny-avatar">${esc((a.institution || a.name || "?").charAt(0).toUpperCase())}</div>
						<div class="mny-grow"><div><b>${esc(a.name)}</b> ${a.mask ? `<span class="mny-muted">··${esc(a.mask)}</span>` : ""}</div>
							<div class="mny-muted">${[esc(a.institution || ""), esc(a.subtype || ""), a.as_of ? __("updated {0}", [ago(a.as_of)]) : ""].filter(Boolean).join(" · ")}</div></div>
						<div class="mny-amt">${money(a.balance)}</div></div>
					${positions(a)}</section>`).join("")}`
				: `<section class="mny-card mny-empty-state"><h3>${__("No investment accounts yet")}</h3>
					<p class="mny-muted">${__("Connect a bank and mark its investment accounts as personal (Money) to see them here.")}</p></section>`);
			this.bind_banks(this.$body);
		}

		// -- categories ----------------------------------------------------------------------------
		async view_categories() {
			const all = await get("categories", { include_hidden: 1 });
			const kinds = ["Spending", "Bill", "Fund", "Income", "Transfer"];
			const groups = {};
			for (const c of all) (groups[c.category_group || __("Other")] ||= []).push(c);
			$(`<button class="mny-btn mny-btn-primary">${__("New category")}</button>`).appendTo(this.$actions).on("click", () => this.edit_category(null, kinds));
			this.$body.html(`<p class="mny-muted mny-intro">${__("Kinds: spending, bills and funds count as spending; income counts as income; transfers count as neither. Your accountant sees the lines of a category only when it says so.")}</p>
				${Object.entries(groups).map(([g, cs]) => `<section class="mny-card"><h3>${esc(g)}</h3>
				${cs.map((c) => `<button class="mny-row mny-row-link" data-cat="${esc(c.name)}">
					<span class="mny-grow ${c.hidden ? "mny-muted" : ""}">${esc(c.name)}${c.hidden ? ` · ${__("hidden")}` : ""}</span>
					${c.share_with_accountant ? `<span class="mny-pill">${__("Accountant sees")}</span>` : ""}
					<span class="mny-pill mny-pill-${esc(c.kind.toLowerCase())}">${esc(__(c.kind))}</span></button>`).join("")}
				</section>`).join("")}`);
			this.$body.find("[data-cat]").on("click", (e) => this.edit_category(all.find((c) => c.name === e.currentTarget.dataset.cat), kinds));
		}

		edit_category(c, kinds) {
			const groups = [...new Set(this.categories.map((x) => x.category_group).filter(Boolean))];
			const d = new frappe.ui.Dialog({
				title: c ? esc(c.name) : __("New category"),
				fields: [
					...(c ? [] : [{ fieldname: "category_name", fieldtype: "Data", label: __("Name"), reqd: 1 }]),
					{ fieldname: "category_group", fieldtype: "Autocomplete", label: __("Group"), options: groups, default: c ? c.category_group : "" },
					{ fieldname: "kind", fieldtype: "Select", label: __("Kind"), options: kinds, default: c ? c.kind : "Spending", reqd: 1 },
					{ fieldname: "share_with_accountant", fieldtype: "Check", label: __("Your accountant sees its lines"), default: c ? c.share_with_accountant : 0 },
					{ fieldname: "hidden", fieldtype: "Check", label: __("Hidden (not offered for new lines)"), default: c ? c.hidden : 0 },
				],
				primary_action_label: __("Save"),
				primary_action: async (v) => {
					await post("save_category", { name: c ? c.name : undefined, category_name: c ? c.name : v.category_name, category_group: v.category_group,
						kind: v.kind, hidden: v.hidden ? 1 : 0, share_with_accountant: v.share_with_accountant ? 1 : 0 });
					d.hide();
					this.categories = null;
					this.refresh();
				},
			});
			d.show();
		}
	}

	// A panel over the page: on the right on a wide screen, from the bottom on a phone.
	class Sheet {
		constructor(app) {
			this.app = app;
			this.stack = [];
		}

		ensure() {
			if (this.$el) return;
			this.$el = $(`<div class="mny-sheet-wrap" hidden><div class="mny-sheet-scrim"></div>
				<div class="mny-sheet" role="dialog" aria-modal="true">
					<header><button class="mny-icon-btn mny-sheet-back" hidden title="${__("Back")}">${icon("back")}</button>
						<div class="mny-grow"><h2></h2><div class="mny-muted mny-sheet-sub"></div></div>
						<button class="mny-icon-btn mny-sheet-close" title="${__("Close")}">${icon("close")}</button></header>
					<div class="mny-sheet-body"></div></div></div>`).appendTo(document.body);
			this.$body = this.$el.find(".mny-sheet-body");
			this.$el.find(".mny-sheet-scrim, .mny-sheet-close").on("click", () => this.close());
			this.$el.find(".mny-sheet-back").on("click", () => this.back());
			$(document).on("keydown.mny-sheet", (e) => { if (e.key === "Escape" && !this.$el.prop("hidden") && !window.cur_dialog?.display) this.close(); });
		}

		// `push`: keep what's open, so Back returns to it (a line opened from a list).
		open(title, subtitle, push = false) {
			this.ensure();
			if (push && !this.$el.prop("hidden")) {
				this.stack.push({ title: this.$el.find("h2").text(), sub: this.$el.find(".mny-sheet-sub").text(), $content: this.$body.children().detach() });
			} else {
				this.stack = [];
			}
			this.$el.find("h2").text(title || "");
			this.$el.find(".mny-sheet-sub").text(subtitle || "");
			this.$el.find(".mny-sheet-back").prop("hidden", !this.stack.length);
			this.$body.html(`<div class="mny-loading">${__("Loading...")}</div>`);
			this.$el.prop("hidden", false);
			document.body.classList.add("mny-sheet-open");
		}

		body(html) {
			this.$body.html(html);
		}

		back() {
			const prev = this.stack.pop();
			if (!prev) return this.close();
			this.$el.find("h2").text(prev.title);
			this.$el.find(".mny-sheet-sub").text(prev.sub);
			this.$body.empty().append(prev.$content);
			this.$el.find(".mny-sheet-back").prop("hidden", !this.stack.length);
		}

		close() {
			if (!this.$el) return;
			this.stack = [];
			this.$el.prop("hidden", true);
			document.body.classList.remove("mny-sheet-open");
		}
	}
})();
