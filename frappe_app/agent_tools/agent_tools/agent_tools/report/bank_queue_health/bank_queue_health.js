frappe.query_reports["Bank Queue Health"] = {
	filters: [
		{ fieldname: "bank_account", label: __("Bank Account"), fieldtype: "Link", options: "Bank Account" },
	],
};
