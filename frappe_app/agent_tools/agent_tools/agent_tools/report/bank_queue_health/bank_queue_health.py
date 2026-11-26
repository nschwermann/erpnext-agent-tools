"""Bank Queue Health: every submitted bank line by queue state, and the lines in no state (must be 0)."""

from frappe import _

from agent_tools import bank_queue


def execute(filters=None):
	filters = filters or {}
	h = bank_queue.health(filters.get("bank_account"))
	by_state = bank_queue.counts(filters.get("bank_account"))
	columns = [
		{"fieldname": "state", "label": _("State"), "fieldtype": "Data", "width": 220},
		{"fieldname": "lines", "label": _("Lines"), "fieldtype": "Int", "width": 120},
		{"fieldname": "oldest", "label": _("Oldest imported"), "fieldtype": "Datetime", "width": 200},
	]
	data = [{"state": s, "lines": by_state[s].n if s in by_state else 0, "oldest": by_state[s].oldest if s in by_state else None}
			for s in ("Not Examined", "Proposed", "Needs Person", "Reconciled")]
	data.append({"state": _("Labelled, but the facts disagree"), "lines": h["mislabeled"]})
	summary = [
		{"label": _("Unreconciled lines in no state"), "value": h["in_no_state"], "datatype": "Int",
		 "indicator": "Green" if h["ok"] else "Red"},
		{"label": _("Oldest of them, minutes"), "value": round(h["oldest_age_seconds"] / 60), "datatype": "Int",
		 "indicator": "Green" if h["ok"] else "Orange"},
		{"label": _("Need a person"), "value": h["by_state"]["Needs Person"], "datatype": "Int", "indicator": "Blue"},
		{"label": _("Proposed, awaiting review"), "value": h["by_state"]["Proposed"], "datatype": "Int", "indicator": "Blue"},
	]
	message = _("Sweep: {0}").format(h["sweep"] or _("idle"))
	return columns, data, message, None, summary
