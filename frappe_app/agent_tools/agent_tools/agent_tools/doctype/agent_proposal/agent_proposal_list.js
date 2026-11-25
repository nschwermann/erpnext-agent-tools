frappe.listview_settings["Agent Proposal"] = {
	add_fields: ["status", "proposal_type"],
	get_indicator(doc) {
		const colors = { Pending: "orange", Applied: "green", Rejected: "gray", Failed: "red" };
		return [__(doc.status), colors[doc.status], "status,=," + doc.status];
	},
	onload(listview) {
		if (!frappe.user.has_role("Agent Approver")) return;
		for (const action of ["approve", "reject"]) {
			listview.page.add_actions_menu_item(action === "approve" ? __("Approve") : __("Reject"), () => {
				const names = listview.get_checked_items(true);
				if (!names.length) return frappe.msgprint(__("Select proposals first"));
				agent_tools.review(names, action, () => listview.refresh());
			});
		}
	},
};
