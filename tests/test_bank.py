from eat.bank import read_lines


def test_statement_lines(tmp_path):
    csv = tmp_path / "s.csv"
    csv.write_text("Date,Description,Amount,Reference\n"
                   "2026-11-03,CHINS GAS,-52.14,\n"
                   "2026-11-03,CHINS GAS,-52.14,\n"
                   "2026-11-04, DEPOSIT ,\"$1,200.00\",77\n")
    lines = read_lines(csv)
    assert [(l["amount"], l["occurrence"]) for l in lines] == [(-52.14, 1), (-52.14, 2), (1200.0, 1)]
    assert lines[2]["description"] == "DEPOSIT" and lines[2]["reference"] == "77"
