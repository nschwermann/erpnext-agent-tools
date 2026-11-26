const OPEN = ["Pending", "Failed"];
const COLORS = { Pending: "orange", Applied: "green", Rejected: "gray", Failed: "red" };

frappe.listview_settings["Agent Proposal"] = {
	add_fields: ["status", "proposal_type", "description", "decision", "tier", "agent_concerns", "agent_concern"],
	formatters: {
		// An agent raised a concern: show how many, with the latest as the tooltip.
		agent_concerns(value, df, doc) {
			if (!value) return "";
			const tip = frappe.utils.escape_html(doc.agent_concern || "");
			return `<span class="indicator-pill red" title="${tip}">${cint(value)}</span>`;
		},
		// Rules and new parties have no amount; show a blank, not $0.00.
		amount(value) {
			return value ? format_currency(value) : "";
		},
		// The server's score, colored by tier: Bulk green, Review orange, Hold red.
		confidence(value, df, doc) {
			const color = { Bulk: "green", Review: "orange", Hold: "red" }[doc.tier] || "gray";
			const text = doc.tier === "Review" && !value ? __("Review") : `${cint(value)}%`;
			return `<span class="indicator-pill ${color}" title="${__(doc.tier || "")}">${text}</span>`;
		},
		// The last column: Approve and Reject on an open proposal's row, like QuickBooks' bank feed;
		// the outcome once it has been reviewed.
		name(value, df, doc) {
			const name = frappe.utils.escape_html(value);
			if (!OPEN.includes(doc.status) || !frappe.user.has_role("Agent Approver")) {
				return `<span class="indicator-pill ${COLORS[doc.status]}" title="${name}">${__(doc.status)}</span>`;
			}
			return `<span class="agent-row-actions" title="${name}" style="display:inline-flex;gap:4px">
				<button class="btn btn-xs btn-primary agent-approve" data-name="${name}">${__("Approve")}</button>
				<button class="btn btn-xs btn-default agent-reject" data-name="${name}">${__("Reject")}</button>
			</span>`;
		},
	},
	get_indicator(doc) {
		return [__(doc.status), COLORS[doc.status], "status,=," + doc.status];
	},
	onload(listview) {
		// No likes, comment counts or "modified" times on proposals: the room goes to Approve and Reject.
		listview.page.wrapper.addClass("agent-proposal-list");
		$(`<style>
			.agent-proposal-list .list-row-container .level-right, .agent-proposal-list .list-liked-by-me { display: none !important; }
			.agent-proposal-list .agent-row-actions .btn { padding: 2px 8px; }
			.agent-proposal-list .list-row-col:has(.agent-row-actions) { overflow: visible; flex: 0 0 150px; max-width: none; }
		</style>`).appendTo(listview.page.wrapper);
		if (!frappe.user.has_role("Agent Approver")) return;

		for (const action of ["approve", "reject"]) {
			listview.page.add_actions_menu_item(action === "approve" ? __("Approve") : __("Reject"), () => {
				const names = listview.get_checked_items(true);
				if (!names.length) return frappe.msgprint(__("Select proposals first"));
				agent_tools.review(names, action, () => listview.refresh());
			});
		}
		// Row buttons sit inside the row link; handle them before the row opens the form.
		listview.$result.on("click", ".agent-approve, .agent-reject", (e) => {
			e.preventDefault();
			e.stopPropagation();
			const $btn = $(e.currentTarget);
			const action = $btn.hasClass("agent-approve") ? "approve" : "reject";
			// Approve posts at once, so block a double click; Reject opens a dialog that can be cancelled.
			if (action === "approve") $btn.closest(".agent-row-actions").find("button").prop("disabled", true);
			agent_tools.review([$btn.attr("data-name")], action, () => listview.refresh(), { quick: true });
		});
	},
};
