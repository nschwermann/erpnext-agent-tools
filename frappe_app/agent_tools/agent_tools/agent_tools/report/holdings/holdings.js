frappe.query_reports["Holdings"] = {
	filters: [{ fieldname: "company", label: __("Whose"), fieldtype: "Select", options: ["", "Personal", "Business"] }],
};
