frappe.ui.form.on("Agent Proposal", {
	refresh(frm) {
		const colors = { Pending: "orange", Applied: "green", Rejected: "gray", Failed: "red" };
		if (!frm.is_new()) frm.page.set_indicator(__(frm.doc.status), colors[frm.doc.status]);
		if (frm.doc.preview) {
			const note = __("Written by the server from the payload, so this is exactly what approval runs.");
			frm.set_intro(
				`<pre style="margin:0 0 6px;white-space:pre-wrap">${frappe.utils.escape_html(frm.doc.preview)}</pre><small>${note}</small>`,
				colors[frm.doc.status]
			);
		}
		if (!frm.is_new() && ["Pending", "Failed"].includes(frm.doc.status) && frappe.user.has_role("Agent Approver")) {
			frm.add_custom_button(__("Approve"), () => agent_tools.review([frm.doc.name], "approve", () => frm.reload_doc())).addClass("btn-primary");
			frm.add_custom_button(__("Reject"), () => agent_tools.review([frm.doc.name], "reject", () => frm.reload_doc()));
		}
		if (frm.doc.result_name) {
			frm.add_custom_button(__("Open {0}", [__(frm.doc.result_doctype)]), () =>
				frappe.set_route("Form", frm.doc.result_doctype, frm.doc.result_name)
			);
		}
	},
});
