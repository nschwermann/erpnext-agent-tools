// Plaid Link for Bank Connections. Multi-Item Link links several banks in one session; update mode
// (a connection given) signs in to one bank again or shares accounts opened since.
frappe.provide("agent_tools");

const PLAID_JS = "https://cdn.plaid.com/link/v2/stable/link-initialize.js";

agent_tools.load_plaid = function () {
	if (window.Plaid) return Promise.resolve();
	return new Promise((resolve, reject) => {
		const s = document.createElement("script");
		s.src = PLAID_JS;
		s.onload = resolve;
		s.onerror = () => reject(new Error("Couldn't load Plaid Link"));
		document.head.appendChild(s);
	});
};

// `after`: called with the saved connections instead of opening the first one (the Money page stays put).
agent_tools.connect_banks = async function (connection, phone, consent, after) {
	const r = await frappe.call({ method: "agent_tools.plaid.link_token", args: { connection, phone, consent }, freeze: true });
	await agent_tools.load_plaid();
	const link_token = r.message.link_token;
	let done = false;
	// What Link did, step by step: whether Plaid recognized a returning user (Passport), which banks
	// it offered as saved, and where it sent the person to sign in. Kept on the server for review.
	const events = [];
	const finish = (public_token) => {
		if (done) return;
		done = true;
		frappe
			.call({ method: "agent_tools.plaid.finish", args: { link_token, public_token, connection, events: JSON.stringify(events) },
					freeze: true, freeze_message: __("Saving the connection...") })
			.then((res) => {
				const conns = (res.message || {}).connections || [];
				if (after) return after(conns);
				if (!conns.length) return;
				const todo = conns.filter((c) => c.unassigned);
				frappe.show_alert({ indicator: "green",
					message: __("{0} connected. Assign each account to a company before anything is imported.",
						[conns.map((c) => c.institution_name).join(", ")]) });
				frappe.set_route("Form", "Bank Connection", (todo[0] || conns[0]).name);
			});
	};
	const handler = window.Plaid.create({
		token: link_token,
		onSuccess: (public_token) => finish(public_token || null),
		onEvent: (name, md) => {
			md = md || {};
			events.push({ event: name, view: md.view_name, match: md.match_reason, institution: md.institution_name,
						  selection: md.selection, error: md.error_code, exit: md.exit_status, at: md.timestamp });
			if (name === "HANDOFF") finish(null);
		},
		onExit: (err) => {
			if (err) events.push({ event: "EXIT_ERROR", error: err.error_code, message: err.error_message });
			finish(null);
		},
	});
	handler.open();
};
