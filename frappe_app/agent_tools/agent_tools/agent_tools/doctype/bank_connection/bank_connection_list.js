frappe.listview_settings["Bank Connection"] = {
	add_fields: ["status", "unassigned", "needs_consent"],
	get_indicator(doc) {
		if (doc.status === "Needs Login") return [__("Needs login"), "orange", "status,=,Needs Login"];
		if (doc.status === "Error") return [__("Error"), "red", "status,=,Error"];
		if (doc.status === "Removed") return [__("Removed"), "gray", "status,=,Removed"];
		if (doc.unassigned) return [__("Assign accounts"), "orange", "unassigned,>,0"];
		if (doc.needs_consent) return [__("Needs your OK"), "orange", "needs_consent,=,1"];
		return [__("Active"), "green", "status,=,Active"];
	},
	onload(list) {
		list.page.add_inner_button(__("Books vs Bank"), () => frappe.set_route("query-report", "Books vs Bank"));
		list.page.add_inner_button(__("Upcoming Payments"), () => frappe.set_route("query-report", "Upcoming Payments"));
		list.page.add_inner_button(__("Holdings"), () => frappe.set_route("query-report", "Holdings"));
		list.page.add_inner_button(__("Sync all now"), () =>
			frappe.call("agent_tools.plaid.sync_now").then(() => frappe.show_alert(__("Syncing in the background"))));
	},
	refresh(list) {
		// After the list's own refresh, which hides the primary button of a doctype nobody creates by hand.
		list.page.set_primary_action(__("Connect banks"), () => agent_tools.connect_banks(), "add");
	},
};
