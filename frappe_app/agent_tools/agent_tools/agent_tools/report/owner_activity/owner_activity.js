frappe.query_reports["Owner Activity"] = {
	filters: [
		{ fieldname: "from_date", label: __("From"), fieldtype: "Date", default: frappe.datetime.year_start() },
		{ fieldname: "to_date", label: __("To"), fieldtype: "Date", default: frappe.datetime.get_today() },
		{ fieldname: "show", label: __("Show"), fieldtype: "Select", options: ["", "Income", "Tax", "Business"].join("\n") },
	],
};
