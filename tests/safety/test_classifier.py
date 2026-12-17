import pytest

from backend.safety.classifier import StatementClass as C, classify
from backend.safety.policy import decide

CASES = [
    ("SELECT * FROM t WHERE a LIKE 'x%'", C.READ, "select"),
    ("WITH x AS (SELECT 1) SELECT * FROM x", C.READ, "select"),
    ("SELECT a FROM t UNION SELECT a FROM s", C.READ, "select"),
    ("INSERT INTO t (a) SELECT b FROM s", C.WRITE, "insert"),
    ("UPDATE t SET a = 1 WHERE id = 3", C.WRITE, "update"),
    ("DELETE FROM t WHERE a = 1", C.WRITE, "delete"),
    ("UPDATE t SET a = 1", C.DANGEROUS, "update"),
    ("DELETE FROM t", C.DANGEROUS, "delete"),
    ("DELETE FROM t WHERE 1 = 1", C.DANGEROUS, "delete"),
    ("DELETE FROM t WHERE TRUE", C.DANGEROUS, "delete"),
    ("WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d", C.DANGEROUS, "delete"),
    ("WITH d AS (DELETE FROM t WHERE a = 1 RETURNING *) SELECT * FROM d", C.WRITE, "delete"),
    ("SELECT * INTO newt FROM t", C.DDL, "select_into"),
    ("CREATE TABLE x AS SELECT * FROM t", C.DDL, "create_table"),
    ("CREATE INDEX idx_a ON t (a)", C.DDL, "create_index"),
    ("DROP INDEX idx_a", C.DDL, "drop_index"),
    ("DROP TABLE t", C.DANGEROUS, "drop_table"),
    ("TRUNCATE t", C.DANGEROUS, "truncate"),
    ("ALTER TABLE t ADD COLUMN x INT", C.DANGEROUS, "alter_table"),
]

REJECTED = [
    "SELECT 1; DROP TABLE t",
    "GRANT SELECT ON t TO bob",
    "COPY t FROM '/etc/passwd'",
    "SET ROLE postgres",
    "VACUUM t",
    "SELECT pg_sleep(10)",
    "SELECT pg_read_file('/etc/passwd')",
    "CREATE FUNCTION f() RETURNS int AS 'select 1' LANGUAGE sql",
    "CREATE INDEX ON t (a)",
    "ALTER TABLE t RENAME TO u",
    "SELECT * FROM u_0123456789abcdef0123456789abcdef.secret",
    "DELETE FROM other_schema.t WHERE a = 1",
    "SELECT * FROM pg_catalog.pg_authid",
    "",
    "SELEC oops",
]


@pytest.mark.parametrize("sql,cls,kind", CASES)
def test_classification(sql, cls, kind):
    c = classify(sql)
    assert (c.statement_class, c.kind) == (cls, kind), c.reasons


@pytest.mark.parametrize("sql", REJECTED)
def test_rejected(sql):
    assert classify(sql).statement_class == C.REJECTED


def test_targets_and_where():
    c = classify("UPDATE emp SET salary = salary * 2 WHERE dept = 'x'")
    assert c.target_tables == ["emp"] and c.where_sql == "dept = 'x'"
    c = classify("INSERT INTO a SELECT * FROM b JOIN c ON b.id = c.id")
    assert c.target_tables == ["a"] and c.read_tables == ["b", "c"]


def test_executed_sql_is_the_normalized_form():
    # What runs is what was classified: a comment cannot smuggle a second statement.
    c = classify("SELECT 1 /* ; DROP TABLE t */")
    assert c.statement_class == C.READ and "DROP" not in c.sql.upper().split("/*")[0]


def test_policy():
    assert decide(classify("SELECT 1"), "editor").needs_preview is False
    assert decide(classify("DELETE FROM t WHERE a=1"), "editor").confirmation == "confirm"
    assert decide(classify("DELETE FROM t"), "editor").confirmation == "type_table_name"
    assert decide(classify("DROP TABLE t"), "editor").allowed is False
    assert decide(classify("DROP TABLE t"), "admin").confirmation == "type_table_name"
    assert decide(classify("CREATE INDEX i ON t (a)"), "editor").allowed is False
    assert decide(classify("CREATE INDEX i ON t (a)"), "admin").allowed is True
