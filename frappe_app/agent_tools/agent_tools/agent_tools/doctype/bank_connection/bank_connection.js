frappe.ui.form.on("Bank Connection", {
	setup(frm) {
		frm.set_query("ledger", "accounts", (doc, cdt, cdn) => {
			const row = locals[cdt][cdn];
			return { filters: { company: row.company, is_group: 0, account_type: "Bank" } };
		});
	},
	refresh(frm) {
		// Rows come from the bank: they can't be added or removed by hand.
		frm.set_df_property("accounts", "cannot_add_rows", 1);
		frm.set_df_property("accounts", "cannot_delete_rows", 1);
		const s = frm.doc.status;
		if (s === "Needs Login") {
			frm.dashboard.set_headline(__("The bank wants you to sign in again. Nothing syncs until you do."), "orange");
		} else if (frm.doc.unassigned) {
			frm.dashboard.set_headline(
				__("{0} account(s) have no company yet. Choose a company and ledger account for each (or tick Don't Import), then save. Nothing is imported for an unassigned account.",
					[frm.doc.unassigned]), "orange");
		}
		frm.add_custom_button(s === "Needs Login" ? __("Sign in again") : __("Share more accounts"),
			() => agent_tools.connect_banks(frm.doc.name));
		if (s !== "Needs Login" && s !== "Removed") {
			// Logins linked before payment details and holdings were asked for need the person's OK once.
			const allow = frm.add_custom_button(__("Allow loans and investments"), () => agent_tools.connect_banks(frm.doc.name, null, 1));
			if (frm.doc.needs_consent) allow.removeClass("btn-default").addClass("btn-primary");
			frm.add_custom_button(__("Refresh balances"), () =>
				frappe.call({ method: "agent_tools.plaid.refresh_balances", args: { connection: frm.doc.name } })
					.then(() => frappe.show_alert(__("Refreshing in the background"))));
		}
		if (frm.doc.needs_consent && !frm.doc.unassigned && s === "Active") {
			frm.dashboard.set_headline(__("Plaid needs your OK to read loan payments and holdings here. Click Allow loans and investments (blue, above) and approve it at the bank."), "orange");
		} else if (frm.doc.details_error && !frm.doc.unassigned && s === "Active") {
			frm.dashboard.set_headline(frappe.utils.escape_html(frm.doc.details_error), "orange");
		}
		if (s !== "Needs Login" && s !== "Removed") {
			frm.add_custom_button(__("Sync now"), () =>
				frappe.call({ method: "agent_tools.plaid.sync_now", args: { connection: frm.doc.name } })
					.then(() => frappe.show_alert(__("Syncing in the background"))));
		}
		if ((frm.doc.accounts || []).some((r) => r.company && !r.ledger && !r.ignore)) {
			frm.add_custom_button(__("Create missing ledger accounts"), () => {
				if (frm.is_dirty()) return frappe.msgprint(__("Save first."));
				frappe.call({ method: "agent_tools.plaid.create_ledgers", args: { connection: frm.doc.name }, freeze: true })
					.then((r) => { frappe.show_alert(__("Created {0}", [(r.message || []).join(", ")])); frm.reload_doc(); });
			});
		}
		if ((frm.doc.accounts || []).some((r) => r.bank_account)) {
			frm.add_custom_button(__("Move account"), () => move(frm));
		}
	},
});

function move(frm) {
	const rows = frm.doc.accounts.filter((r) => r.bank_account);
	const d = new frappe.ui.Dialog({
		title: __("Move an account to another company"),
		fields: [
			{ fieldname: "row", fieldtype: "Select", label: __("Account"), reqd: 1,
			  options: rows.map((r) => ({ value: r.name, label: `${r.account_name} ${r.mask || ""} (${r.company})` })) },
			{ fieldname: "company", fieldtype: "Link", options: "Company", label: __("New company"),
			  description: __("Leave empty to make it unassigned again") },
			{ fieldname: "ledger", fieldtype: "Link", options: "Account", label: __("New ledger account"),
			  get_query: () => ({ filters: { company: d.get_value("company"), is_group: 0, account_type: "Bank" } }) },
			{ fieldname: "note", fieldtype: "HTML",
			  options: `<p class="text-muted">${__("Its imported lines are cancelled in the old company and imported again into the new one. Refused if any of them is reconciled or has an open proposal.")}</p>` },
		],
		primary_action_label: __("Move"),
		primary_action(v) {
			frappe.call({ method: "agent_tools.plaid.move_account", freeze: true,
						  args: { connection: frm.doc.name, row: v.row, company: v.company, ledger: v.ledger } })
				.then((r) => { d.hide(); frappe.show_alert(__("Moved; {0} lines will import again", [r.message.cancelled])); frm.reload_doc(); });
		},
	});
	d.show();
}
