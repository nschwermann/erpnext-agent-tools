frappe.query_reports["Upcoming Payments"] = {
	filters: [{ fieldname: "company", label: __("Whose"), fieldtype: "Select", options: ["", "Personal", "Business"] }],
};
