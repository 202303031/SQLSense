"""What changed between two states of a table, what it breaks, and what to do about it.

A report compares an *old* and a *new* side of one table. Each side is a relation (the live
table, a snapshot, or a staged re-upload in `sqlsense_snapshots`) plus its column list and
profile (backend/insights/profile.py). The report has:

  schema      added / removed / retyped columns, and columns that were probably renamed
  findings    data changes: row count, null-rate jumps, lost uniqueness, new duplicate rows,
              values outside the previous min/max
  summary     the above in plain language
  queries     the user's saved queries and recent reads on this table, re-run against both
              sides: does it still run (EXPLAIN as the user's read-only role) and does it
              return the same rows (count + order-independent md5, READ ONLY, with a timeout)
  recommendations  each with an action the UI can take: `inspect` (a read to run),
              `sql_preview` (a write to send through /api/sql/preview, never run directly) or
              `fix_saved_query` (a deterministic rewrite for renamed columns)

Queries are only ever run as the user's `_ro` role. A snapshot or staged relation is made
readable to that role by a GRANT inside the same transaction, which is then rolled back.
"""
from __future__ import annotations

import difflib
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import sqlglot
import sqlglot.expressions as exp
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.audit import log as audit
from backend.core.config import cfg
from backend.db.database import AsyncSessionLocal
from backend.db.isolation import SNAPSHOT_SCHEMA, ro_role, set_user_scope
from backend.db.models import AuditLog, SavedQuery, TableVersion, User
from backend.insights.profile import NUMERIC, TEMPORAL
from backend.safety.classifier import classify

log = logging.getLogger(__name__)

Relation = tuple[str, str]  # (schema, table)


def _setting(key: str, default: Any) -> Any:
    return cfg("insights", key, default=default)


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _rel_sql(rel: Relation) -> str:
    return f"{_ident(rel[0])}.{_ident(rel[1])}"


def _text(sql: str):
    return text(sql.replace(":", "\\:"))  # user SQL: ':word' is not a bind parameter


@dataclass
class Side:
    relation: Relation | None   # None: not stored any more (pruned) or dropped
    columns: list[dict]
    profile: dict | None
    dropped: bool = False
    version_id: str | None = None


# ----------------------------------------------------------------------------- schema diff

def _family(t: str) -> str:
    return "numeric" if t in NUMERIC else "temporal" if t in TEMPORAL else t


def _profile_similarity(a: dict | None, b: dict | None) -> float:
    if not a or not b:
        return 0.0
    checks = [
        abs((a.get("null_rate") or 0) - (b.get("null_rate") or 0)) <= 0.02,
        a.get("distinct") is not None and b.get("distinct") is not None
        and abs(a["distinct"] - b["distinct"]) <= max(1, 0.1 * max(a["distinct"], b["distinct"])),
        a.get("min") == b.get("min") and a.get("max") == b.get("max"),
    ]
    return sum(checks) / len(checks)


def schema_diff(old_cols: list[dict], new_cols: list[dict],
                old_prof: dict | None = None, new_prof: dict | None = None) -> dict[str, Any]:
    """Columns added, removed and retyped. A removed and an added column of the same type
    family whose names, positions and value profiles are similar are reported as a probable
    rename instead (scored, greedy one-to-one match)."""
    o = {c["name"]: c["type"] for c in old_cols}
    n = {c["name"]: c["type"] for c in new_cols}
    opos = {c["name"]: i for i, c in enumerate(old_cols)}
    npos = {c["name"]: i for i, c in enumerate(new_cols)}
    removed = [c for c in o if c not in n]
    added = [c for c in n if c not in o]
    ocp = (old_prof or {}).get("columns", {})
    ncp = (new_prof or {}).get("columns", {})

    candidates = []
    for r in removed:
        for a in added:
            if _family(o[r]) != _family(n[a]):
                continue
            name_sim = difflib.SequenceMatcher(None, r, a).ratio()
            prof_sim = _profile_similarity(ocp.get(r), ncp.get(a))
            score = 0.5 * name_sim + 0.3 * prof_sim + 0.2 * (opos[r] == npos[a])
            if score >= 0.5:
                candidates.append((score, r, a, name_sim, prof_sim))
    renamed, used_r, used_a = [], set(), set()
    for score, r, a, name_sim, prof_sim in sorted(candidates, reverse=True):
        if r in used_r or a in used_a:
            continue
        used_r.add(r)
        used_a.add(a)
        renamed.append({"from": r, "to": a, "type": n[a], "confidence": "high" if score >= 0.75 else "medium",
                        "score": round(score, 2), "evidence": {"name_similarity": round(name_sim, 2),
                                                               "profile_similarity": round(prof_sim, 2),
                                                               "same_position": opos[r] == npos[a]}})
    return {
        "added": [{"column": c, "type": n[c]} for c in added if c not in used_a],
        "removed": [{"column": c, "type": o[c]} for c in removed if c not in used_r],
        "retyped": [{"column": c, "from": o[c], "to": n[c]} for c in o if c in n and o[c] != n[c]],
        "renamed": renamed,
    }


def has_breaking_schema_change(sd: dict) -> bool:
    return bool(sd["removed"] or sd["retyped"] or sd["renamed"])


# ----------------------------------------------------------------------------- data diff

def _outside(new: Any, old: Any, below: bool) -> bool:
    if new is None or old is None:
        return False
    if isinstance(new, float) != isinstance(old, float):
        return False
    return new < old if below else new > old


def data_findings(old_prof: dict | None, new_prof: dict | None, renamed: dict[str, str]) -> list[dict]:
    if not old_prof or not new_prof:
        return []
    jump = float(_setting("null_rate_jump", 0.05))
    out: list[dict] = []

    before, after = old_prof["row_count"], new_prof["row_count"]
    if before != after:
        pct = round((after - before) / before * 100, 1) if before else None
        out.append({"kind": "row_count", "severity": "warning" if pct is not None and pct <= -20 else "info",
                    "before": before, "after": after, "delta": after - before, "pct": pct})
    if new_prof.get("duplicate_rows", 0) > old_prof.get("duplicate_rows", 0):
        out.append({"kind": "new_duplicates", "severity": "warning",
                    "before": old_prof.get("duplicate_rows", 0), "after": new_prof["duplicate_rows"]})

    ncols = new_prof.get("columns", {})
    for col, o in old_prof.get("columns", {}).items():
        name = renamed.get(col, col)
        nw = ncols.get(name)
        if not nw:
            continue
        if nw["null_rate"] - o["null_rate"] > jump:
            out.append({"kind": "null_rate_jump", "severity": "warning", "column": name,
                        "before": o["null_rate"], "after": nw["null_rate"]})
        if o.get("unique") and not nw.get("unique") and new_prof["row_count"] > 0:
            out.append({"kind": "lost_uniqueness", "severity": "warning", "column": name,
                        "distinct": nw.get("distinct"), "rows": new_prof["row_count"]})
        if o.get("type") == nw.get("type") and (_outside(nw.get("min"), o.get("min"), True)
                                                or _outside(nw.get("max"), o.get("max"), False)):
            out.append({"kind": "out_of_range", "severity": "info", "column": name, "type": nw.get("type"),
                        "before": {"min": o.get("min"), "max": o.get("max")},
                        "after": {"min": nw.get("min"), "max": nw.get("max")}})
    return out


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def _num(v: Any) -> str:
    return f"{v:g}" if isinstance(v, float) else str(v)


def summarize(table: str, sd: dict, findings: list[dict], quality: dict, queries: list[dict]) -> str:
    """Plain-language 'what changed'."""
    parts: list[str] = []
    for r in sd["renamed"]:
        parts.append(f"Column '{r['from']}' looks renamed to '{r['to']}'.")
    if sd["added"]:
        parts.append(f"{len(sd['added'])} column(s) added: {', '.join(c['column'] for c in sd['added'])}.")
    if sd["removed"]:
        parts.append(f"{len(sd['removed'])} column(s) removed: {', '.join(c['column'] for c in sd['removed'])}.")
    for c in sd["retyped"]:
        parts.append(f"Column '{c['column']}' changed type from {c['from']} to {c['to']}.")
    for f in findings:
        k = f["kind"]
        if k == "row_count":
            pct = f" ({'+' if f['delta'] > 0 else ''}{f['pct']}%)" if f["pct"] is not None else ""
            parts.append(f"Rows went from {f['before']:,} to {f['after']:,}{pct}.")
        elif k == "new_duplicates":
            parts.append(f"{f['after']} duplicate row(s) now (was {f['before']}).")
        elif k == "null_rate_jump":
            parts.append(f"Missing values in '{f['column']}' rose from {_pct(f['before'])} to {_pct(f['after'])}.")
        elif k == "lost_uniqueness":
            parts.append(f"'{f['column']}' is no longer unique ({f['distinct']} distinct values in {f['rows']} rows).")
        elif k == "out_of_range":
            b, a = f["before"], f["after"]
            parts.append(f"'{f['column']}' has values outside its previous range "
                         f"({_num(b['min'])}–{_num(b['max'])} → {_num(a['min'])}–{_num(a['max'])}).")
    if quality.get("before") is not None and quality.get("after") is not None and quality["before"] != quality["after"]:
        parts.append(f"Data quality score {quality['before']} → {quality['after']}.")
    broken = [q for q in queries if q["status"] == "broken"]
    changed = [q for q in queries if q["status"] == "changed"]
    if broken:
        fixable = sum(1 for q in broken if q.get("fix"))
        parts.append(f"{len(broken)} of your queries on {table} no longer run"
                     + (f" ({fixable} can be fixed automatically)." if fixable else "."))
    if changed:
        parts.append(f"{len(changed)} of your queries on {table} now return different results.")
    return " ".join(parts) or f"No changes to {table}'s columns, row count or data quality."


# ----------------------------------------------------------------------------- recommendations

def _literal(v: Any, col_type: str | None) -> str:
    if isinstance(v, float):
        return repr(int(v)) if v.is_integer() else repr(v)
    return "'" + str(v).replace("'", "''") + "'" + (f"::{col_type}" if col_type in TEMPORAL else "")


def recommendations(table: str, new_columns: list[dict], findings: list[dict], queries: list[dict]) -> list[dict]:
    t = _ident(table)
    out: list[dict] = []
    for f in findings:
        k, col = f["kind"], _ident(f["column"]) if f.get("column") else None
        if k == "null_rate_jump":
            out.append({"title": f"Look at rows missing '{f['column']}'", "reason": "Missing values jumped",
                        "action": {"type": "inspect", "sql": f"SELECT * FROM {t} WHERE {col} IS NULL LIMIT 50"}})
        elif k == "lost_uniqueness":
            out.append({"title": f"Find duplicate values of '{f['column']}'",
                        "reason": f"'{f['column']}' was unique before",
                        "action": {"type": "inspect", "sql": f"SELECT {col}, count(*) AS n FROM {t} GROUP BY {col} "
                                                             f"HAVING count(*) > 1 ORDER BY n DESC LIMIT 50"}})
        elif k == "new_duplicates" and new_columns:
            cols = ", ".join(_ident(c["name"]) for c in new_columns)
            out.append({"title": "Remove exact duplicate rows", "reason": f"{f['after']} duplicate row(s)",
                        "action": {"type": "sql_preview",
                                   "sql": f"DELETE FROM {t} WHERE ctid NOT IN (SELECT min(ctid) FROM {t} GROUP BY {cols})"}})
        elif k == "out_of_range":
            b = f["before"]
            conds = [f"{col} < {_literal(b['min'], f.get('type'))}" if b.get("min") is not None else None,
                     f"{col} > {_literal(b['max'], f.get('type'))}" if b.get("max") is not None else None]
            out.append({"title": f"Check new extreme values of '{f['column']}'", "reason": "Outside the previous range",
                        "action": {"type": "inspect", "sql": f"SELECT * FROM {t} WHERE {' OR '.join(c for c in conds if c)} "
                                                             f"ORDER BY {col} LIMIT 50"}})
    for q in queries:
        if q["status"] != "broken":
            continue
        if q.get("fix") and q["source"] == "saved":
            out.append({"title": f"Fix saved query '{q['name']}'", "reason": q["fix"]["reason"],
                        "action": {"type": "fix_saved_query", "saved_query_id": q["id"], "sql": q["fix"]["sql"]}})
        elif q.get("fix"):
            out.append({"title": "Use the updated version of a recent query", "reason": q["fix"]["reason"],
                        "action": {"type": "inspect", "sql": q["fix"]["sql"]}})
        else:
            out.append({"title": f"Review {'saved query ' + repr(q['name']) if q['source'] == 'saved' else 'a recent query'}",
                        "reason": q.get("error") or "It no longer runs", "action": None})
    return out


# ----------------------------------------------------------------------------- SQL rewriting

def rewrite_tables(sql: str, mapping: dict[str, Relation]) -> str:
    """Point unqualified references to `mapping`'s tables at another relation. The original
    name stays as the alias, so `employees.salary` keeps working."""
    node = sqlglot.parse_one(sql, read="postgres")
    ctes = {c.alias_or_name for c in node.find_all(exp.CTE)}
    for t in list(node.find_all(exp.Table)):
        if t.name in mapping and not t.args.get("db") and t.name not in ctes:
            schema, name = mapping[t.name]
            if not t.args.get("alias"):
                t.set("alias", exp.TableAlias(this=exp.to_identifier(t.name)))
            t.set("this", exp.to_identifier(name, quoted=True))
            t.set("db", exp.to_identifier(schema, quoted=True))
    return node.sql(dialect="postgres")


def rename_columns(sql: str, renames: dict[str, str]) -> str:
    """Deterministic fix for renamed columns. Bare projections keep their old output name."""
    node = sqlglot.parse_one(sql, read="postgres")
    for sel in node.find_all(exp.Select):
        sel.set("expressions", [
            exp.alias_(e, e.name) if isinstance(e, exp.Column) and e.name in renames else e
            for e in sel.expressions])
    for col in list(node.find_all(exp.Column)):
        if col.name in renames:
            col.set("this", exp.to_identifier(renames[col.name]))
    return node.sql(dialect="postgres")


# ----------------------------------------------------------------------------- running queries

async def _as_reader(s: AsyncSession, user: User, grants: list[Relation]) -> None:
    """Make this transaction read-only as the user's _ro role, able to read `grants` too.
    The GRANTs are rolled back with the transaction, so they never become visible elsewhere."""
    for rel in grants:
        if rel[0] == SNAPSHOT_SCHEMA:
            await s.execute(text(f"GRANT SELECT ON {_rel_sql(rel)} TO {ro_role(user.schema_name)}"))
    await s.execute(text("SET TRANSACTION READ ONLY"))
    await set_user_scope(s, user.schema_name, "ro", timeout_s=int(_setting("compare_timeout_seconds", 5)))


def _err(e: Exception) -> str:
    return str(getattr(e, "orig", None) or e).strip().splitlines()[0][:300]


async def _explain(user: User, sql: str, rel: Relation) -> str | None:
    async with AsyncSessionLocal() as s:
        try:
            await _as_reader(s, user, [rel])
            await s.execute(_text(f"EXPLAIN {sql}"))
            return None
        except Exception as e:  # noqa: BLE001 - the error is the result
            return _err(e)
        finally:
            await s.rollback()


async def _fingerprint(user: User, sql: str, rel: Relation) -> dict | None:
    """Row count and an order-independent checksum of the result."""
    async with AsyncSessionLocal() as s:
        try:
            await _as_reader(s, user, [rel])
            row = (await s.execute(_text(
                f"SELECT count(*) AS n, md5(coalesce(string_agg(md5(q::text), '' ORDER BY md5(q::text)), '')) AS h "
                f"FROM ({sql}) AS q"))).one()
            return {"rows": int(row.n), "checksum": row.h}
        except Exception as e:  # noqa: BLE001
            return {"error": _err(e)}
        finally:
            await s.rollback()


async def check_query(user: User, sql: str, table: str, old: Side | None, new: Side,
                      renamed: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {"status": "unknown", "error": None, "fix": None, "before": None, "after": None}
    if new.relation is None:
        out.update(status="broken" if new.dropped else "unknown",
                   error=f"Table {table} was dropped" if new.dropped else "The new version is no longer stored")
        return out
    new_sql = rewrite_tables(sql, {table: new.relation})
    err = await _explain(user, new_sql, new.relation)
    if err:
        out.update(status="broken", error=err)
        if not renamed:
            return out
        fixed = rename_columns(sql, renamed)
        if fixed == sql or await _explain(user, rewrite_tables(fixed, {table: new.relation}), new.relation):
            return out
        out["fix"] = {"sql": fixed, "reason": "Renamed column(s): " + ", ".join(f"{a} → {b}" for a, b in renamed.items())}
        new_sql = rewrite_tables(fixed, {table: new.relation})
    out["after"] = await _fingerprint(user, new_sql, new.relation)
    if old is not None and old.relation is not None:
        out["before"] = await _fingerprint(user, rewrite_tables(sql, {table: old.relation}), old.relation)
    a, b = out["after"] or {}, out["before"] or {}
    if out["status"] == "broken":
        return out
    if "error" in a or "error" in b:
        out.update(status="unknown", error=a.get("error") or b.get("error"))
    elif not b:
        out["status"] = "ok"
    else:
        out["status"] = "unchanged" if (a["rows"], a["checksum"]) == (b["rows"], b["checksum"]) else "changed"
    return out


async def collect_queries(user: User, table: str, datasource_id: str | None) -> list[dict]:
    """Saved queries plus distinct recent successful reads (from the audit log) on `table`."""
    out: list[dict] = []
    seen: set[str] = set()

    def reads_table(sql: str) -> str | None:
        c = classify(sql)
        return c.sql if c.is_read and table in c.read_tables else None

    async with AsyncSessionLocal() as s:
        stmt = select(SavedQuery).where(SavedQuery.user_id == user.id).order_by(SavedQuery.created_at)
        if datasource_id:
            stmt = stmt.where((SavedQuery.datasource_id == datasource_id) | SavedQuery.datasource_id.is_(None))
        for q in (await s.execute(stmt)).scalars():
            if norm := reads_table(q.sql):
                seen.add(norm)
                out.append({"source": "saved", "id": q.id, "name": q.name, "sql": norm})

    limit = int(_setting("recent_queries", 20))
    recent = 0
    async with audit.user_history_session(user.id) as s:  # RLS: only this user's history
        rows = (await s.execute(
            select(AuditLog.id, AuditLog.final_sql_executed, AuditLog.original_nl_request)
            .where(AuditLog.action_type.in_(["nl_query", "sql_read"]), AuditLog.status == "executed",
                   AuditLog.final_sql_executed.is_not(None))
            .order_by(AuditLog.timestamp.desc()).limit(500))).all()
    for audit_id, sql, nl in rows:
        if recent >= limit:
            break
        norm = reads_table(sql)
        if norm and norm not in seen:
            seen.add(norm)
            recent += 1
            out.append({"source": "recent", "id": audit_id, "name": nl, "sql": norm})
    return out


# ----------------------------------------------------------------------------- the report

async def build_report(user: User, table: str, old: Side | None, new: Side, *,
                       datasource_id: str | None, persist: bool) -> dict[str, Any]:
    """`persist`: record each saved query's status (only when `new` is the live table)."""
    sd = schema_diff(old.columns if old else [], new.columns, old.profile if old else None, new.profile)
    renamed = {r["from"]: r["to"] for r in sd["renamed"]}
    findings = data_findings(old.profile if old else None, new.profile, renamed)
    quality = {"before": (old.profile or {}).get("quality_score") if old else None,
               "after": (new.profile or {}).get("quality_score")}

    queries = []
    for q in await collect_queries(user, table, datasource_id):
        queries.append({**q, **await check_query(user, q["sql"], table, old, new, renamed)})
    if persist:
        await _persist_statuses(queries)

    return {
        "table": table,
        "row_count": {"before": (old.profile or {}).get("row_count") if old else None,
                      "after": (new.profile or {}).get("row_count")},
        "schema": sd, "findings": findings, "quality": quality,
        "summary": summarize(table, sd, findings, quality, queries),
        "queries": queries,
        "recommendations": recommendations(table, new.columns, findings, queries),
    }


async def _persist_statuses(queries: list[dict]) -> None:
    saved = {q["id"]: q for q in queries if q["source"] == "saved"}
    if not saved:
        return
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as s:
        for sq in (await s.execute(select(SavedQuery).where(SavedQuery.id.in_(saved)))).scalars():
            q = saved[sq.id]
            sq.last_status = {"unchanged": "ok"}.get(q["status"], q["status"])
            sq.last_error, sq.last_checked_at = q.get("error"), now
        await s.commit()


async def side_of(s: AsyncSession, user: User, v: TableVersion | None) -> Side | None:
    """A version as a report side. Versions from before profiles existed are profiled now."""
    from backend.safety import versions

    if v is None:
        return None
    rel = await versions.relation_of(s, user.schema_name, v)
    profile = v.profile
    if profile is None and rel is not None:
        profile = await versions.safe_profile(s, _rel_sql(rel), v.columns)
    return Side(rel, v.columns or [], profile, dropped=v.is_dropped, version_id=v.id)


async def version_report(user: User, version_id: str) -> dict[str, Any] | None:
    from backend.safety import versions

    async with AsyncSessionLocal() as s:
        v = (await s.execute(select(TableVersion).where(TableVersion.id == version_id,
                                                        TableVersion.user_id == user.id))).scalars().first()
        if v is None:
            return None
        parent = await s.get(TableVersion, v.parent_id) if v.parent_id else None
        new, old = await side_of(s, user, v), await side_of(s, user, parent)
        latest = await versions.latest_version(s, user.id, v.table_name)
        meta = {"id": v.id, "table": v.table_name, "version": v.version, "action": v.action,
                "parent_id": v.parent_id, "created_at": v.created_at}
        is_live, datasource_id = latest is not None and latest.id == v.id, v.datasource_id
    report = await build_report(user, meta["table"], old, new, datasource_id=datasource_id, persist=is_live)
    return {"version": meta, "profile": new.profile, **report}
