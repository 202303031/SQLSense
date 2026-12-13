"""Phase 4: pure parts of change detection (no database)."""
from backend.insights.changes import data_findings, rename_columns, rewrite_tables, schema_diff, summarize
from backend.insights.profile import quality_score


def cols(*pairs):
    return [{"name": n, "type": t} for n, t in pairs]


def prof(rows, dup=0, **columns):
    return {"row_count": rows, "duplicate_rows": dup, "columns": columns}


def col(type_="bigint", null_rate=0.0, distinct=3, unique=True, mn=None, mx=None):
    return {"type": type_, "null_rate": null_rate, "distinct": distinct, "unique": unique, "min": mn, "max": mx}


def test_schema_diff_added_removed_retyped():
    sd = schema_diff(cols(("id", "bigint"), ("name", "text"), ("dept", "text")),
                     cols(("id", "text"), ("name", "text"), ("bonus", "double precision")))
    assert sd["added"] == [{"column": "bonus", "type": "double precision"}]
    assert sd["removed"] == [{"column": "dept", "type": "text"}]
    assert sd["retyped"] == [{"column": "id", "from": "bigint", "to": "text"}]
    assert sd["renamed"] == []


def test_schema_diff_detects_rename_by_name_position_and_profile():
    old = cols(("id", "bigint"), ("salary", "bigint"))
    new = cols(("id", "bigint"), ("base_salary", "bigint"))
    p_old = prof(3, salary=col(mn=100.0, mx=300.0))
    p_new = prof(3, base_salary=col(mn=100.0, mx=300.0))
    sd = schema_diff(old, new, p_old, p_new)
    assert [(r["from"], r["to"], r["confidence"]) for r in sd["renamed"]] == [("salary", "base_salary", "high")]
    assert sd["added"] == [] and sd["removed"] == []


def test_schema_diff_unrelated_columns_are_not_a_rename():
    sd = schema_diff(cols(("id", "bigint"), ("salary", "bigint")), cols(("id", "bigint"), ("city", "text")))
    assert sd["renamed"] == [] and sd["removed"][0]["column"] == "salary" and sd["added"][0]["column"] == "city"


def test_data_findings():
    old = prof(4, id=col(distinct=4, mn=1.0, mx=4.0), name=col("text", distinct=4))
    new = prof(6, dup=1, id=col(distinct=5, unique=False, mn=1.0, mx=9.0),
               name=col("text", null_rate=0.3333, distinct=4, unique=False))
    kinds = {(f["kind"], f.get("column")) for f in data_findings(old, new, {})}
    assert kinds == {("row_count", None), ("new_duplicates", None), ("lost_uniqueness", "id"),
                     ("out_of_range", "id"), ("null_rate_jump", "name"), ("lost_uniqueness", "name")}


def test_small_null_rate_change_is_not_flagged():
    old = prof(100, x=col(null_rate=0.10, distinct=90, unique=False))
    new = prof(100, x=col(null_rate=0.14, distinct=86, unique=False))
    assert data_findings(old, new, {}) == []


def test_findings_follow_renames():
    old = prof(2, salary=col(mn=1.0, mx=2.0, distinct=2))
    new = prof(2, pay=col(mn=1.0, mx=5.0, distinct=2))
    assert [f["column"] for f in data_findings(old, new, {"salary": "pay"})] == ["pay"]


def test_summary_is_plain_language():
    sd = schema_diff(cols(("a", "bigint")), cols(("a", "bigint"), ("b", "text")))
    s = summarize("t", sd, [{"kind": "row_count", "before": 4, "after": 6, "delta": 2, "pct": 50.0}],
                  {"before": 100, "after": 90}, [{"status": "broken", "fix": None}])
    assert "1 column(s) added: b." in s and "Rows went from 4 to 6 (+50.0%)." in s
    assert "Data quality score 100 → 90." in s and "1 of your queries on t no longer run." in s
    assert summarize("t", schema_diff([], []), [], {}, []) == "No changes to t's columns, row count or data quality."


def test_rename_columns_keeps_output_names():
    fixed = rename_columns("SELECT name, salary FROM employees WHERE salary > 100 ORDER BY salary", {"salary": "pay"})
    assert fixed == "SELECT name, pay AS salary FROM employees WHERE pay > 100 ORDER BY pay"


def test_rewrite_tables_keeps_alias_and_skips_ctes():
    out = rewrite_tables("SELECT employees.name FROM employees", {"employees": ("sqlsense_snapshots", "s_1")})
    assert out == 'SELECT employees.name FROM "sqlsense_snapshots"."s_1" AS employees'
    cte = rewrite_tables("WITH employees AS (SELECT 1 AS x) SELECT * FROM employees",
                         {"employees": ("sqlsense_snapshots", "s_1")})
    assert "sqlsense_snapshots" not in cte


def test_quality_score():
    assert quality_score(10, 0, {"a": col(distinct=10)}) == 100
    assert quality_score(10, 5, {"a": col(null_rate=0.5, distinct=1)}) == 100 - 25 - 15 - 20
    assert quality_score(0, 0, {}) == 0
