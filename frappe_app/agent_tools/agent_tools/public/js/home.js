// The switch between the owner's two homes: Money (personal) and the business books. Only the owner
// sees it; the accountant has only the business page.
frappe.provide("agent_tools");

agent_tools.home_switch = function ($parent, current, company) {
	const item = (key, route, label) =>
		`<a href="/desk/${route}" class="${key === current ? "active" : ""}" data-route="${route}">${frappe.utils.escape_html(label)}</a>`;
	const $s = $(`<div class="money-switch">${item("personal", "money", __("Personal"))}${item("business", "business", company ? __("{0} (business)", [company]) : __("Business"))}</div>`)
		.prependTo($parent);
	$s.on("click", "a", (e) => {
		e.preventDefault();
		frappe.set_route(e.currentTarget.dataset.route);
	});
	return $s;
};
