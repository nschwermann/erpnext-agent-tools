frappe.query_reports["Books vs Bank"] = {
	filters: [{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company" }],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "difference" && data && Math.abs(data.difference) >= 0.01) value = `<span style="color: var(--red-600)">${value}</span>`;
		return value;
	},
};
