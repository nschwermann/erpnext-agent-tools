from datetime import date

from eat.qbo.client import QBOClient
from eat.qbo.extract import month_ends


def test_month_ends_stop_at_the_snapshot_date():
    assert month_ends(date(2024, 11, 15), date(2025, 2, 10)) == [
        date(2024, 11, 30), date(2024, 12, 31), date(2025, 1, 31), date(2025, 2, 10)]
    assert month_ends(date(2024, 2, 1), date(2024, 2, 29)) == [date(2024, 2, 29)]


def test_query_all_pages_until_a_short_page(monkeypatch):
    client = QBOClient.__new__(QBOClient)  # no credentials needed
    seen = []

    def fake_get(endpoint, params=None):
        seen.append(params["query"])
        start = int(params["query"].split("STARTPOSITION ")[1].split()[0])
        n = 1000 if start < 2001 else 7
        return {"QueryResponse": {"Invoice": [{"Id": str(start + i)} for i in range(n)]}}

    monkeypatch.setattr(client, "get", fake_get)
    rows = list(client.query_all("Invoice"))
    assert len(rows) == 2007
    assert [q.split("STARTPOSITION ")[1].split()[0] for q in seen] == ["1", "1001", "2001"]
    assert all("ORDERBY Id" in q for q in seen)
