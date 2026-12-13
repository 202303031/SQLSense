from backend.ingest.csv_loader import clean_identifier, dedupe_columns


def test_clean_identifier():
    assert clean_identifier("First Name") == "first_name"
    assert clean_identifier("2024 sales") == "col_2024_sales"
    assert clean_identifier("  $$ ") == "col"
    assert len(clean_identifier("x" * 100)) == 63


def test_dedupe_columns():
    assert dedupe_columns(["a", "A", "a "]) == ["a", "a_2", "a_3"]
