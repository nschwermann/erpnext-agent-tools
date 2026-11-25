frappe.listview_settings["Agent Action Log"] = {
	add_fields: ["outcome"],
	get_indicator(doc) {
		const colors = { OK: "green", Denied: "red", Error: "orange" };
		return [__(doc.outcome), colors[doc.outcome], "outcome,=," + doc.outcome];
	},
};
