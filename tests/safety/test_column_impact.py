"""Phase 8: a write's preview says which columns change and how (D37)."""
import pytest
from sqlalchemy import text

from backend.safety.classifier import classify
from backend.safety.impact import columns_of
from tests.conftest import admin_session, make_admin, register, upload_csv

COLS = ["id", "name", "salary"]


def impacts(sql: str, cols=COLS) -> list[dict]:
    return [i.to_json() for i in columns_of(classify(sql), cols)]


# ---------------------------------------------------------------- from the statement alone

def test_update_lists_its_set_columns():
    assert impacts("UPDATE employees SET salary = salary * 2, name = NULL WHERE id > 1") == [
        {"name": "salary", "action": "update", "expression": "salary * 2"},
        {"name": "name", "action": "update", "expression": "NULL"}]


@pytest.mark.parametrize("sql, expected", [
    ("DELETE FROM employees WHERE id = 1", [(c, "delete") for c in COLS]),
    ("TRUNCATE employees", [(c, "delete") for c in COLS]),
    ("DROP TABLE employees", [(c, "drop") for c in COLS]),
    ("INSERT INTO employees (id, name) VALUES (9, 'x')", [("id", "insert"), ("name", "insert")]),
    ("INSERT INTO employees VALUES (9, 'x', 1)", [(c, "insert") for c in COLS]),
])
def test_whole_row_statements(sql, expected):
    assert [(i["name"], i["action"]) for i in impacts(sql)] == expected


def test_alter_actions():
    assert impacts("ALTER TABLE employees ADD COLUMN bonus int, DROP COLUMN salary") == [
        {"name": "bonus", "action": "add", "new_type": "INT"}, {"name": "salary", "action": "drop"}]
    assert impacts("ALTER TABLE employees RENAME COLUMN name TO full_name") == [
        {"name": "name", "action": "rename", "new_name": "full_name"}]
    assert impacts("ALTER TABLE employees ALTER COLUMN salary TYPE numeric") == [
        {"name": "salary", "action": "retype", "new_type": "DECIMAL"}]
    assert impacts("ALTER TABLE employees ALTER COLUMN salary SET NOT NULL") == [{"name": "salary", "action": "alter"}]


def test_reads_and_indexes_change_no_columns():
    assert impacts("CREATE INDEX ix_s ON employees (salary)") == []


# ---------------------------------------------------------------- measured on the dry run

async def preview(client, h, sql, ds=None):
    r = await client.post("/api/sql/preview", headers=h, json={"sql": sql, "datasource_id": ds})
    assert r.status_code == 200, r.text
    return r.json()


async def test_update_counts_real_changes_and_samples_before_and_after(client):
    h = await register(client)
    ds = await upload_csv(client, h)  # id,name,salary: (1,ann,100) (2,bob,200) (3,cy,300)
    p = await preview(client, h, "UPDATE employees SET salary = salary * 2, name = NULL WHERE id <= 2", ds)
    assert p["affected_rows"] == 2
    cols = {c["name"]: c for c in p["columns"]}
    assert cols["salary"] | {} == {"name": "salary", "action": "update", "expression": "salary * 2",
                                    "rows_changed": 2, "nulls_added": 0}
    assert cols["name"]["rows_changed"] == 2 and cols["name"]["nulls_added"] == 2
    before = sorted(p["sample_before"]["rows"])
    assert p["sample_before"]["columns"] == ["id", "name", "salary"] and before == [[1, "ann", 100], [2, "bob", 200]]
    by_id = {row[0]: i for i, row in enumerate(p["sample_before"]["rows"])}
    assert p["sample_after"]["salary"][by_id[1]] == 200 and p["sample_after"]["salary"][by_id[2]] == 400
    assert p["sample_after"]["name"] == [None, None]


async def test_values_that_stay_the_same_are_not_counted(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    p = await preview(client, h, "UPDATE employees SET salary = salary, name = upper(name) WHERE id = 1", ds)
    cols = {c["name"]: c for c in p["columns"]}
    assert cols["salary"]["rows_changed"] == 0 and cols["name"]["rows_changed"] == 1
    assert p["sample_after"]["name"] == ["ANN"]


async def test_update_without_where_is_measured_on_every_row(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    p = await preview(client, h, "UPDATE employees SET salary = 0", ds)
    assert p["statement_class"] == "DANGEROUS"
    assert p["columns"][0]["rows_changed"] == 3 and len(p["sample_before"]["rows"]) == 3


async def test_delete_and_insert_report_rows_per_column(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    p = await preview(client, h, "DELETE FROM employees WHERE salary > 150", ds)
    assert [(c["name"], c["action"], c["rows_changed"]) for c in p["columns"]] == [
        ("id", "delete", 2), ("name", "delete", 2), ("salary", "delete", 2)]
    assert p["sample_after"] is None and len(p["sample_before"]["rows"]) == 2
    p = await preview(client, h, "INSERT INTO employees (id, name) VALUES (4, 'dee')", ds)
    assert [(c["name"], c["rows_changed"]) for c in p["columns"]] == [("id", 1), ("name", 1)]


async def test_update_from_another_table_lists_columns_without_counts(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    await upload_csv(client, h, name="raises", body=b"id,pct\n1,10\n")
    p = await preview(client, h, "UPDATE employees SET salary = salary + r.pct FROM raises r WHERE r.id = employees.id", ds)
    assert p["affected_rows"] == 1
    assert p["columns"] == [{"name": "salary", "action": "update", "expression": "salary + r.pct"}]
    assert p["sample_after"] is None


async def test_alter_preview_lists_the_dropped_column(client):
    h = await register(client)
    await make_admin(client, h)
    ds = await upload_csv(client, h)
    p = await preview(client, h, "ALTER TABLE employees DROP COLUMN salary", ds)
    assert p["columns"] == [{"name": "salary", "action": "drop"}]


async def test_audit_log_keeps_the_columns_without_samples(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    p = await preview(client, h, "UPDATE employees SET salary = 1 WHERE id = 3", ds)
    r = await client.post(f"/api/sql/changes/{p['change_request_id']}/confirm", headers=h, json={"confirm": True})
    assert r.status_code == 200, r.text
    async with admin_session() as s:
        rows = (await s.execute(text("SELECT action_type, status, affected_columns FROM audit_log "
                                     "WHERE change_request_id = :c ORDER BY timestamp"), {"c": p["change_request_id"]})).all()
    expected = [{"name": "salary", "action": "update", "rows_changed": 1, "nulls_added": 0}]
    assert [(a, st) for a, st, _ in rows] == [("preview", "previewed"), ("execute", "confirmed"), ("execute", "executed")]
    assert all(cols == expected for _, _, cols in rows)
    hist = (await client.get("/api/history", headers=h, params={"datasource_id": ds})).json()["items"]
    assert any(e["affected_columns"] == expected for e in hist)
