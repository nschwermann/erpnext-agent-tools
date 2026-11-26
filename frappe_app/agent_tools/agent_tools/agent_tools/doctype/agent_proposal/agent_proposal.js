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
		if (frm.doc.agent_concerns) {
			// The agent's concerns are their own records; the proposal itself is unchanged.
			frappe.db
				.get_list("Agent Proposal Concern", {
					filters: { proposal: frm.doc.name },
					fields: ["concern", "suggested_action", "flag", "raised_by", "tier_before", "tier_after", "creation"],
					order_by: "creation asc",
				})
				.then((rows) => {
					const esc = frappe.utils.escape_html;
					const items = rows.map((r) => {
						const flag = r.flag ? ` <span class="indicator-pill red">${esc(r.flag)}</span>` : "";
						const tier = r.tier_before !== r.tier_after ? ` (${esc(r.tier_before)} to ${esc(r.tier_after)})` : "";
						const suggest = r.suggested_action ? `<br><small>${__("Suggests")}: ${esc(r.suggested_action)}</small>` : "";
						return `<li><b>${esc(r.raised_by)}</b>${flag}${tier}: ${esc(r.concern)}${suggest}</li>`;
					});
					frm.dashboard.add_comment(
						`<b>${__("Agent concerns")}</b><ul style="margin:4px 0 0 16px">${items.join("")}</ul>`,
						"red",
						true
					);
				});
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
