"""The bank queue's state rules and batching (frappe_app/agent_tools/agent_tools/logic.py), no bench needed."""

import pytest

from agent_tools import logic
from agent_tools.logic import NEEDS_PERSON, NOT_EXAMINED, PROPOSED, RECONCILED


# -- states ----------------------------------------------------------------------------

@pytest.mark.parametrize("current", [NOT_EXAMINED, PROPOSED, NEEDS_PERSON, RECONCILED, None, ""])
def test_a_reconciled_line_is_reconciled_whatever_its_label(current):
    assert logic.next_state("Reconciled", False, current) == RECONCILED
    assert logic.next_state("Reconciled", True, current) == RECONCILED


@pytest.mark.parametrize("current", [NOT_EXAMINED, PROPOSED, NEEDS_PERSON, RECONCILED, None])
def test_an_open_proposal_makes_it_proposed(current):
    assert logic.next_state("Unreconciled", True, current) == PROPOSED
    assert logic.next_state("Unreconciled", True, current, "Rejected") == PROPOSED


@pytest.mark.parametrize("review", ["Rejected", "Failed"])
def test_a_rejected_or_failed_proposal_hands_the_line_to_a_person(review):
    assert logic.next_state("Unreconciled", False, PROPOSED, review) == NEEDS_PERSON
    assert logic.next_state("Unreconciled", False, NOT_EXAMINED, review) == NEEDS_PERSON


def test_a_line_the_engine_left_stays_with_a_person():
    assert logic.next_state("Unreconciled", False, NEEDS_PERSON) == NEEDS_PERSON


def test_a_partial_approval_sends_the_rest_back_to_the_engine():
    assert logic.next_state("Unreconciled", False, PROPOSED, "Applied") == NOT_EXAMINED
    assert logic.next_state("Unreconciled", False, NEEDS_PERSON, "Applied") == NOT_EXAMINED


@pytest.mark.parametrize("stale", [PROPOSED, RECONCILED, None, ""])
def test_a_label_the_facts_contradict_goes_back_to_the_engine(stale):
    # Proposed with no open proposal, or Reconciled while unreconciled: never trusted, so never hidden.
    assert logic.next_state("Unreconciled", False, stale) == NOT_EXAMINED


def test_every_combination_lands_in_exactly_one_known_state():
    for status in ("Unreconciled", "Reconciled", "Settled"):
        for pending in (True, False):
            for current in (*logic.QUEUE_STATES, None, ""):
                for review in (None, "Applied", "Rejected", "Failed"):
                    assert logic.next_state(status, pending, current, review) in logic.QUEUE_STATES


# -- batching ----------------------------------------------------------------------------

class Queue:
    """A fake bank queue: lines keyed by (date, name), each with a state."""

    def __init__(self, n, start=0):
        self.state = {}
        self.add(n, start)
        self.fetches = []
        self.added = False

    def add(self, n, start=0, day="2026-12-01"):
        for i in range(start, start + n):
            self.state[(day, f"BT-{i:06d}")] = NOT_EXAMINED
        self.added = True

    def fetch(self, after, limit):
        self.fetches.append(after)
        keys = sorted(k for k, s in self.state.items() if s == NOT_EXAMINED and (after is None or k > after))
        return [(k, k) for k in keys[:limit]]

    def dirty(self):
        was, self.added = self.added, False
        return was


def test_drain_examines_past_the_first_batch_when_earlier_lines_stay_open():
    """The bug: 500 lines with open proposals stayed Unreconciled, so every run reread them and stopped."""
    q = Queue(1200)
    examined = []

    def examine(key):
        examined.append(key)
        q.state[key] = PROPOSED  # still unreconciled: an open proposal, awaiting review
        return "filed"

    totals = logic.drain(q.fetch, examine, batch=500, dirty=q.dirty)
    assert len(examined) == 1200 == len(set(examined))
    assert set(q.state.values()) == {PROPOSED}
    assert totals["filed"] == 1200 and totals["examined"] == 1200


def test_drain_is_idempotent():
    q = Queue(300)

    def examine(key):
        q.state[key] = NEEDS_PERSON
        return "needs_person"

    logic.drain(q.fetch, examine, batch=100, dirty=q.dirty)
    again = logic.drain(q.fetch, examine, batch=100, dirty=q.dirty)
    assert again["examined"] == 0 and again["passes"] == 1


def test_lines_added_mid_sweep_before_the_cursor_are_not_missed():
    """A history import adds lines dated before where the sweep has got to."""
    q = Queue(400, start=1000)
    seen = []

    def examine(key):
        seen.append(key)
        q.state[key] = PROPOSED
        if len(seen) == 250:
            q.add(50, start=0, day="2020-01-01")   # older than every line already examined
        return "filed"

    totals = logic.drain(q.fetch, examine, batch=100, dirty=q.dirty)
    assert len(seen) == 450 and NOT_EXAMINED not in q.state.values()
    assert totals["passes"] >= 2


def test_lines_added_after_the_last_pass_starts_are_caught_by_the_dirty_mark():
    q = Queue(10)
    state = {"first": True}

    def dirty():
        was = q.dirty()
        if state["first"]:  # the reset at the start of the first pass
            state["first"] = False
            return was
        if not was and len([s for s in q.state.values() if s == PROPOSED]) == 10 and len(q.state) == 10:
            q.add(5, start=100)  # committed just after the pass read its last page
            return True
        return was

    def examine(key):
        q.state[key] = PROPOSED
        return "filed"

    logic.drain(q.fetch, examine, batch=4, dirty=dirty)
    assert NOT_EXAMINED not in q.state.values() and len(q.state) == 15


def test_keyset_pages_never_overlap_or_skip():
    q = Queue(1000)
    pages = []

    def examine(key):
        pages.append(key)
        return "skipped"  # someone else decided it: the line leaves the set
    def fetch(after, limit):
        page = q.fetch(after, limit)
        for k, _ in page:
            q.state[k] = PROPOSED
        return page

    logic.drain(fetch, examine, batch=137, dirty=q.dirty)
    assert pages == sorted(pages) and len(pages) == 1000 == len(set(pages))


def test_drain_stops_even_if_a_line_never_changes_state():
    q = Queue(3)
    totals = logic.drain(q.fetch, lambda key: "stuck", batch=2, dirty=q.dirty, max_passes=4)
    assert totals["passes"] == 4  # bounded; the health check is what reports such a line


# -- the agent's concerns ---------------------------------------------------------------

@pytest.mark.parametrize("tier,flag,after", [
    ("Bulk", None, "Review"), ("Review", None, "Hold"), ("Hold", None, "Hold"),
    ("Bulk", "possible_duplicate", "Hold"), ("Review", "history_looks_wrong", "Hold"), ("Bulk", "amount_unusual", "Review"),
])
def test_a_concern_only_ever_lowers_the_tier(tier, flag, after):
    assert logic.concern_tier(tier, flag) == after
    assert logic.TIERS.index(logic.concern_tier(tier, flag)) >= logic.TIERS.index(tier)


def test_words_the_matched_payee_does_not_have():
    assert logic.words_not_in_payee("LANTERN CAFE SUPPLY CO 4471", ["Lantern Cafe"]) == ["SUPPLY"]
    assert logic.words_not_in_payee("POS DEBIT LANTERN CAFE #4471", ["Lantern Cafe"]) == []
    assert logic.words_not_in_payee("STARBUCKS GIFT CARDS", ["Starbucks"]) == ["GIFT", "CARDS"]


# -- recording a payment -----------------------------------------------------------------

def test_a_named_party_paying_in_full_scores_highest():
    full, _ = logic.score_payment(True, True, 1, 10)
    part, _ = logic.score_payment(True, False, 1, 10)
    unnamed, _ = logic.score_payment(False, True, 1, 10)
    assert full > part > unnamed and full >= 90


def test_several_invoices_for_the_same_amount_cap_the_payment_score():
    score, reasons = logic.score_payment(True, True, 3, 10)
    assert score <= 55 and "3 open invoices for this amount" in reasons
