import sublime
import sublime_plugin
import sqlite3
import re
import csv
import io
import os
import itertools
import time
import threading
import html
import json
from collections import OrderedDict

try:
    from .sil_field_hover import (
        parse_row_at_point,
        parse_csv_column_at_point,
        get_header_fields,
        is_sil_or_csv_view,
        show_field_popup,
        detect_csv_delimiter,
    )
except Exception:
    parse_row_at_point = None
    parse_csv_column_at_point = None
    get_header_fields = None
    is_sil_or_csv_view = lambda view: False
    show_field_popup = None
    detect_csv_delimiter = None

ACTIVE_COMPLETIONS = {
    "columns": [],
    "tables": [],
    "table": "DATA",
    "column_types": {},
}

QUERY_HISTORY = []
SAVED_QUERIES = []
_HISTORY_LOCK = threading.Lock()
_HISTORY_LOADED = False
SIL_DB_CACHE = OrderedDict()
SCRATCHPAD_SESSIONS = SIL_DB_CACHE
_CACHE_LOCK = threading.Lock()
SCRATCHPAD_PHANTOMS = {}
SCRATCHPAD_PANEL_NAME = "sil_sql_scratchpad"
QUERY_BAR_PANEL_NAME = "sil_sql_query_bar"
QUERY_BAR_PHANTOMS = {}
QUERY_BAR_STATE = {}
SIL_PROGRESS_PHANTOMS = {}
SIL_PROGRESS_PANEL_NAME = "sil_progress"
SIL_CACHE_STATUS_KEY = "sil_cache_status"
SIL_SQL_SYNTAX = "Packages/RapscallionSILTools/SIL SQL.sublime-syntax"


class SilIngestionCancelled(Exception):
    """Raised cooperatively when the user cancels an active SIL/CSV ingestion."""
    pass


def _get_query_store_path():
    try:
        pkg_dir = sublime.packages_path()
        if pkg_dir:
            return os.path.join(pkg_dir, "User", "RapscallionSILTools_queries.json")
    except Exception:
        pass
    return None


def _ensure_query_store_loaded(force=False, store_path=None):
    global _HISTORY_LOADED
    settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    if not settings.get("persist_query_history", True):
        return

    with _HISTORY_LOCK:
        if _HISTORY_LOADED and not force:
            return
        path = store_path or _get_query_store_path()
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if isinstance(data, dict):
                    raw_hist = data.get("history", [])
                    if isinstance(raw_hist, list):
                        max_hist = int(settings.get("query_history_max", 50) or 50)
                        clean_hist = [str(q).strip() for q in raw_hist if str(q).strip()]
                        QUERY_HISTORY[:] = clean_hist[:max_hist] if max_hist > 0 else clean_hist
                    raw_saved = data.get("saved", [])
                    if isinstance(raw_saved, list):
                        clean_saved = [
                            {"name": str(s.get("name", "")).strip(), "sql": str(s.get("sql", "")).strip()}
                            for s in raw_saved
                            if isinstance(s, dict) and s.get("name") and s.get("sql")
                        ]
                        SAVED_QUERIES[:] = clean_saved
            except Exception as e:
                print(f"[RapscallionSILTools] Failed to load query store: {e}")
        _HISTORY_LOADED = True


def _save_query_store(history_snapshot, saved_snapshot, store_path=None):
    path = store_path or _get_query_store_path()
    if not path:
        return
    with _HISTORY_LOCK:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            merged_saved = list(saved_snapshot)
            merged_hist = list(history_snapshot)
            payload = {
                "history": merged_hist,
                "saved": merged_saved,
            }
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
        except Exception as e:
            print(f"[RapscallionSILTools] Failed to save query store: {e}")


def save_named_query(name, sql, store_path=None):
    """Saves or updates a named/starred query in SAVED_QUERIES and persists to disk."""
    clean_name = (name or "").strip()
    clean_sql = (sql or "").strip()
    if not clean_name or not clean_sql:
        return False
    _ensure_query_store_loaded(store_path=store_path)
    updated = False
    for entry in SAVED_QUERIES:
        if entry.get("name", "").lower() == clean_name.lower():
            entry["name"] = clean_name
            entry["sql"] = clean_sql
            updated = True
            break
    if not updated:
        SAVED_QUERIES.insert(0, {"name": clean_name, "sql": clean_sql})
    settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    if settings.get("persist_query_history", True):
        _save_query_store(list(QUERY_HISTORY), list(SAVED_QUERIES), store_path=store_path)
    return True


def delete_named_query(name, store_path=None):
    """Deletes a saved query by name from SAVED_QUERIES and persists to disk."""
    clean_name = (name or "").strip().lower()
    if not clean_name:
        return False
    _ensure_query_store_loaded(store_path=store_path)
    before = len(SAVED_QUERIES)
    SAVED_QUERIES[:] = [e for e in SAVED_QUERIES if e.get("name", "").lower() != clean_name]
    if len(SAVED_QUERIES) == before:
        return False
    settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    if settings.get("persist_query_history", True):
        _save_query_store(list(QUERY_HISTORY), list(SAVED_QUERIES), store_path=store_path)
    return True


def plugin_loaded():
    _ensure_query_store_loaded()


def _assign_sil_sql_syntax(view):
    """Assigns the SQLite-aware SIL SQL syntax, falling back to Sublime's built-in SQL syntax."""
    try:
        view.assign_syntax(SIL_SQL_SYNTAX)
    except Exception:
        try:
            view.assign_syntax("Packages/SQL/SQL.sublime-syntax")
        except Exception:
            pass

_MUTATING_SQL_VERBS = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "REPLACE",
    "TRUNCATE",
    "VACUUM",
    "ATTACH",
    "DETACH",
}

_MUTATING_SQL_RE = re.compile(
    r"^\s*(?:--[^\n]*\n\s*|/\*.*?\*/\s*)*(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|VACUUM|ATTACH|DETACH)\b",
    re.IGNORECASE | re.DOTALL,
)


def _skip_sql_ws_and_comments(sql, pos):
    """Advance index past whitespace, `--` line comments, and `/* ... */` block comments."""
    n = len(sql)
    while pos < n:
        ch = sql[pos]
        if ch.isspace():
            pos += 1
            continue
        if ch == "-" and pos + 1 < n and sql[pos + 1] == "-":
            nl = sql.find("\n", pos + 2)
            pos = (nl + 1) if nl != -1 else n
            continue
        if ch == "/" and pos + 1 < n and sql[pos + 1] == "*":
            end = sql.find("*/", pos + 2)
            pos = (end + 2) if end != -1 else n
            continue
        break
    return pos


def _scan_sql_quoted(sql, pos):
    """Advance index past a quoted literal/identifier ('...', "...", `...`, or [...])."""
    n = len(sql)
    q = sql[pos]
    pos += 1
    if q == "[":
        end = sql.find("]", pos)
        return (end + 1) if end != -1 else n
    while pos < n:
        idx = sql.find(q, pos)
        if idx == -1:
            return n
        if idx + 1 < n and sql[idx + 1] == q:
            pos = idx + 2
            continue
        return idx + 1
    return n


def split_sql_statements(sql):
    """Split a SQL script into non-empty statements on top-level semicolons."""
    if not sql:
        return []
    stmts = []
    n = len(sql)
    i = 0
    stmt_start = 0
    has_code = False

    while i < n:
        ch = sql[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            nl = sql.find("\n", i + 2)
            i = (nl + 1) if nl != -1 else n
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            i = (end + 2) if end != -1 else n
            continue
        if ch in ("'", '"', "`", "["):
            has_code = True
            i = _scan_sql_quoted(sql, i)
            continue
        if ch == ";":
            chunk = sql[stmt_start:i].strip()
            if chunk and has_code:
                stmts.append(chunk)
            stmt_start = i + 1
            has_code = False
            i += 1
            continue
        has_code = True
        i += 1

    tail = sql[stmt_start:].strip()
    if tail and has_code:
        stmts.append(tail)
    return stmts


def classify_sql_statement(sql):
    """Return the main SQL verb ('SELECT', 'UPDATE', 'DELETE', 'INSERT', 'REPLACE', etc.), handling CTEs."""
    if not sql:
        return "OTHER"
    n = len(sql)
    i = _skip_sql_ws_and_comments(sql, 0)
    if i >= n:
        return "OTHER"

    m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", sql[i:])
    if not m:
        return "OTHER"
    verb = m.group(0).upper()
    if verb != "WITH":
        return verb

    # Skip WITH [RECURSIVE] cte_name [(cols)] AS [NOT] [MATERIALIZED] ( ... ) [, ...]
    i = _skip_sql_ws_and_comments(sql, i + len(m.group(0)))
    if i < n and sql[i:].upper().startswith("RECURSIVE"):
        m_rec = re.match(r"RECURSIVE\b", sql[i:], re.IGNORECASE)
        if m_rec:
            i = _skip_sql_ws_and_comments(sql, i + len(m_rec.group(0)))

    depth = 0
    saw_cte_body = False
    while i < n:
        i = _skip_sql_ws_and_comments(sql, i)
        if i >= n:
            break
        ch = sql[i]
        if ch in ("'", '"', "`", "["):
            i = _scan_sql_quoted(sql, i)
            continue
        if ch == "(":
            depth += 1
            saw_cte_body = True
            i += 1
            continue
        if ch == ")":
            if depth > 0:
                depth -= 1
            i += 1
            continue
        if depth > 0:
            i += 1
            continue
        if ch == ",":
            saw_cte_body = False
            i += 1
            continue
        mw = re.match(r"[A-Za-z_][A-Za-z0-9_]*", sql[i:])
        if mw:
            w = mw.group(0).upper()
            if saw_cte_body and w in ("SELECT", "UPDATE", "DELETE", "INSERT", "REPLACE"):
                return w
            i += len(mw.group(0))
            continue
        i += 1

    return "WITH"


def _top_level_sql_text(stmt):
    """Return depth-0 SQL text with strings, comments, and parenthesized subqueries stripped."""
    chars = []
    n = len(stmt)
    i = 0
    depth = 0
    while i < n:
        ch = stmt[i]
        if ch == "-" and i + 1 < n and stmt[i + 1] == "-":
            nl = stmt.find("\n", i + 2)
            i = (nl + 1) if nl != -1 else n
            chars.append(" ")
            continue
        if ch == "/" and i + 1 < n and stmt[i + 1] == "*":
            end = stmt.find("*/", i + 2)
            i = (end + 2) if end != -1 else n
            chars.append(" ")
            continue
        if ch in ("'", '"', "`", "["):
            i = _scan_sql_quoted(stmt, i)
            chars.append(" ")
            continue
        if ch == "(":
            depth += 1
            chars.append(" ")
            i += 1
            continue
        if ch == ")":
            if depth > 0:
                depth -= 1
            chars.append(" ")
            i += 1
            continue
        chars.append(ch if depth == 0 else " ")
        i += 1
    return "".join(chars)


def is_unfiltered_dml(sql):
    """Return 'UPDATE' or 'DELETE' if any statement mutates rows without a top-level WHERE clause."""
    for stmt in split_sql_statements(sql):
        verb = classify_sql_statement(stmt)
        if verb in ("UPDATE", "DELETE"):
            top = _top_level_sql_text(stmt)
            if not re.search(r"\bWHERE\b", top, re.IGNORECASE):
                return verb
    return None


def is_mutating_sql(sql):
    """Return True if any SQL statement in `sql` modifies schema or data."""
    if not sql:
        return False
    stmts = split_sql_statements(sql)
    if not stmts:
        return bool(_MUTATING_SQL_RE.match(sql))
    return any(classify_sql_statement(s) in _MUTATING_SQL_VERBS for s in stmts)


def _close_conn_safe(conn):
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


def _get_view_disk_sig(view):
    """Return (mtime, size) if view is backed by an unmodified file on disk, else None."""
    try:
        file_name = view.file_name()
        if file_name and not view.is_dirty() and os.path.isfile(file_name):
            st = os.stat(file_name)
            return (st.st_mtime, st.st_size)
    except Exception:
        pass
    return None


def _get_settings_sig(settings):
    return (
        settings.get("multi_table_behavior", "prompt"),
        settings.get("type_inference_sample_size", 100),
    )


def _is_conn_alive(conn):
    if conn is None:
        return False
    try:
        conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def evict_view_session(view_id):
    """Remove and close the cached SQLite session for `view_id`."""
    with _CACHE_LOCK:
        session = SIL_DB_CACHE.pop(view_id, None)
    if session:
        _close_conn_safe(session.get("conn"))


def clear_all_sessions():
    """Close and clear all cached SQLite sessions across all views."""
    with _CACHE_LOCK:
        sessions = list(SIL_DB_CACHE.values())
        SIL_DB_CACHE.clear()
    for session in sessions:
        _close_conn_safe(session.get("conn"))

    for st in list(QUERY_BAR_STATE.values()):
        sess = st.get("session") if st else None
        if sess and sess.get("ephemeral"):
            _close_conn_safe(sess.get("conn"))
    QUERY_BAR_STATE.clear()
    QUERY_BAR_PHANTOMS.clear()
    for pset in list(SIL_PROGRESS_PHANTOMS.values()):
        try:
            pset.update([])
        except Exception:
            pass
    SIL_PROGRESS_PHANTOMS.clear()
    try:
        for w in sublime.windows():
            for v in w.views():
                if v.is_valid():
                    v.erase_status(SIL_CACHE_STATUS_KEY)
    except Exception:
        pass


def _format_compact_rows(count):
    n = int(count or 0)
    if n >= 1000000:
        return f"{n / 1000000.0:.2f}M"
    if n >= 1000:
        return f"{n / 1000.0:.1f}k"
    return f"{n:,}"


def _format_progress_summary(session, elapsed_s=None):
    if not isinstance(session, dict):
        return ""
    total_rows = int(session.get("total_rows") or 0)
    tables = session.get("tables") or {}
    tcount = len(tables)
    tbl_part = f" ({tcount} tables)" if tcount > 1 else ""
    time_part = f" in {elapsed_s:.1f}s" if elapsed_s is not None else ""
    return f"{total_rows:,} rows{tbl_part}{time_part}"


def update_cache_status_indicator(view, settings=None):
    """Update or clear the persistent `sil_cache_status` badge on `view`."""
    try:
        if not view or not view.is_valid():
            return
        if settings is None:
            settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        if not settings.get("status_bar_cache_indicator", True):
            view.erase_status(SIL_CACHE_STATUS_KEY)
            return
        session = get_cached_session(view, settings)
        if not session:
            view.erase_status(SIL_CACHE_STATUS_KEY)
            return
        total_rows = int(session.get("total_rows") or 0)
        tables = session.get("tables") or {}
        tcount = len(tables)
        compact = _format_compact_rows(total_rows)
        if session.get("has_pending_updates"):
            p_badge = format_pending_badge(session.get("pending_counts") or {})
            badge = f"SIL Updated: {p_badge} pending" if p_badge else "SIL Updated: pending"
        else:
            badge = f"SIL Ready: {compact} rows" if total_rows > 0 else "SIL Ready"
        if tcount > 1:
            badge += f" · {tcount} tables"
        view.set_status(SIL_CACHE_STATUS_KEY, badge)
    except Exception:
        pass


class _CountingTextStream:
    """Line-iterable wrapper tracking characters read without using stream.tell()."""

    def __init__(self, stream, total_size=0):
        self._stream = stream
        self.total_size = int(total_size or 0)
        self.chars_read = 0

    def __iter__(self):
        return self

    def __next__(self):
        line = next(self._stream)
        self.chars_read += len(line)
        return line

    def progress_pct(self):
        if self.total_size <= 0:
            return None
        return min(99, int((self.chars_read * 100) / self.total_size))


def plugin_unloaded():
    """Ensure all in-memory SQLite connections are closed on plugin reload or exit."""
    clear_all_sessions()


def _enforce_lru_limit(max_views, exclude_id=None):
    """Evict least-recently-used cached sessions when cache size exceeds `max_views`."""
    if not max_views or max_views <= 0:
        return
    to_close = []
    with _CACHE_LOCK:
        while len(SIL_DB_CACHE) > max_views:
            evicted_key = None
            for k, sess in SIL_DB_CACHE.items():
                if k == exclude_id:
                    continue
                ev = sess.get("ready_event")
                if ev and not ev.is_set():
                    continue
                evicted_key = k
                break
            if evicted_key is None:
                break
            old_sess = SIL_DB_CACHE.pop(evicted_key, None)
            if old_sess and old_sess.get("conn"):
                to_close.append(old_sess["conn"])
    for c in to_close:
        _close_conn_safe(c)


def get_cached_session(view, settings):
    """
    If `view` has an up-to-date, ready SQLite session in cache, mark it MRU and return it.
    Otherwise return None.
    """
    if not view or not view.is_valid():
        return None
    if not settings.get("cache_sqlite_ingestion", True):
        return None

    vid = view.id()
    cc = view.change_count()
    disk_sig = _get_view_disk_sig(view)
    settings_sig = _get_settings_sig(settings)

    with _CACHE_LOCK:
        session = SIL_DB_CACHE.get(vid)
        if not session:
            return None
        ready_ev = session.get("ready_event")
        if ready_ev and not ready_ev.is_set():
            return None
        if (
            session.get("change_count") != cc
            or session.get("disk_sig") != disk_sig
            or session.get("settings_sig") != settings_sig
            or not session.get("tables")
            or not _is_conn_alive(session.get("conn"))
        ):
            return None
        SIL_DB_CACHE.move_to_end(vid)
        return session


def release_session(session):
    """Close session connection ONLY if the session was marked ephemeral (caching disabled)."""
    if session and session.get("ephemeral"):
        _close_conn_safe(session.get("conn"))


def acquire_or_ingest_session(view, settings, progress=None):
    """
    Return `(session, was_cached)` for `view`.
    - When `cache_sqlite_ingestion` is enabled (default), reuses the cached in-memory SQLite
      connection if `change_count`, `disk_sig`, and `settings_sig` match, or waits if another
      thread is already ingesting `view`, or ingests once and stores in `SIL_DB_CACHE`.
    - When `cache_sqlite_ingestion` is disabled, ingests into an ephemeral session.
    """
    if not view or not view.is_valid():
        return None, False

    cache_enabled = bool(settings.get("cache_sqlite_ingestion", True))
    max_views = int(settings.get("cache_max_views", 5) or 0)

    if not cache_enabled:
        stats = {"rows": 0}
        conn, parsed_tables, is_sil = ingest_view_data(view, settings, progress, stats=stats)
        if not parsed_tables:
            _close_conn_safe(conn)
            return None, False
        ready_ev = threading.Event()
        ready_ev.set()
        return {
            "conn": conn,
            "tables": parsed_tables,
            "table_name": list(parsed_tables.keys())[0],
            "is_sil": is_sil,
            "total_rows": stats["rows"],
            "source_view": view,
            "change_count": view.change_count(),
            "disk_sig": _get_view_disk_sig(view),
            "settings_sig": _get_settings_sig(settings),
            "ready_event": ready_ev,
            "query_lock": threading.Lock(),
            "error": None,
            "ephemeral": True,
            "tracking_ready": False,
            "update_stack": [],
            "next_update_id": 1,
            "has_pending_updates": False,
            "pending_counts": {"inserted": 0, "updated": 0, "deleted": 0},
            "rowid_order": {},
        }, False

    vid = view.id()
    cc = view.change_count()
    disk_sig = _get_view_disk_sig(view)
    settings_sig = _get_settings_sig(settings)

    wait_event = None
    old_conn_to_close = None

    with _CACHE_LOCK:
        existing = SIL_DB_CACHE.get(vid)
        if existing:
            same_state = (
                existing.get("change_count") == cc
                and existing.get("disk_sig") == disk_sig
                and existing.get("settings_sig") == settings_sig
            )
            ev = existing.get("ready_event")
            if same_state and ev and not ev.is_set():
                wait_event = ev
            elif same_state and existing.get("tables") and _is_conn_alive(existing.get("conn")):
                SIL_DB_CACHE.move_to_end(vid)
                return existing, True
            else:
                old_conn_to_close = existing.get("conn")
                SIL_DB_CACHE.pop(vid, None)

        if wait_event is None:
            ready_event = threading.Event()
            session = {
                "conn": None,
                "tables": None,
                "table_name": None,
                "is_sil": None,
                "total_rows": 0,
                "source_view": view,
                "change_count": cc,
                "disk_sig": disk_sig,
                "settings_sig": settings_sig,
                "ready_event": ready_event,
                "query_lock": threading.Lock(),
                "error": None,
                "ephemeral": False,
                "tracking_ready": False,
                "update_stack": [],
                "next_update_id": 1,
                "has_pending_updates": False,
                "pending_counts": {"inserted": 0, "updated": 0, "deleted": 0},
                "rowid_order": {},
            }
            SIL_DB_CACHE[vid] = session
            SIL_DB_CACHE.move_to_end(vid)

    if old_conn_to_close is not None:
        _close_conn_safe(old_conn_to_close)

    if wait_event is not None:
        wait_event.wait()
        with _CACHE_LOCK:
            finished = SIL_DB_CACHE.get(vid)
            if finished and finished.get("tables") and _is_conn_alive(finished.get("conn")):
                SIL_DB_CACHE.move_to_end(vid)
                return finished, True
        return None, False

    _enforce_lru_limit(max_views, exclude_id=vid)

    conn = None
    try:
        stats = {"rows": 0}
        conn, parsed_tables, is_sil = ingest_view_data(view, settings, progress, stats=stats)
        if not parsed_tables:
            _close_conn_safe(conn)
            session["error"] = "No valid tables or rows parsed."
            with _CACHE_LOCK:
                if SIL_DB_CACHE.get(vid) is session:
                    SIL_DB_CACHE.pop(vid, None)
            return None, False

        session["conn"] = conn
        session["tables"] = parsed_tables
        session["table_name"] = list(parsed_tables.keys())[0]
        session["is_sil"] = is_sil
        session["total_rows"] = stats["rows"]
        _populate_session_column_types(session)
        sublime.set_timeout(lambda: update_cache_status_indicator(view, settings), 0)
        return session, False
    except SilIngestionCancelled:
        _close_conn_safe(conn)
        session["error"] = "Ingestion cancelled."
        with _CACHE_LOCK:
            if SIL_DB_CACHE.get(vid) is session:
                SIL_DB_CACHE.pop(vid, None)
        raise
    except Exception as exc:
        _close_conn_safe(conn)
        session["error"] = str(exc)
        with _CACHE_LOCK:
            if SIL_DB_CACHE.get(vid) is session:
                SIL_DB_CACHE.pop(vid, None)
        raise
    finally:
        session["ready_event"].set()


def format_sql_identifier(name):
    """Returns an unquoted SQL identifier when safe, or double-quoted otherwise."""
    if name and re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', name):
        return name
    escaped = str(name).replace('"', '""')
    return f'"{escaped}"'

PRESET_QUERIES = [
    ("Find Duplicate Values in Column", 'SELECT "{col}", COUNT(*) AS "Count" FROM "{table}" GROUP BY "{col}" HAVING COUNT(*) > 1 ORDER BY "Count" DESC;'),
    ("Find Null or Empty Rows", 'SELECT * FROM "{table}" WHERE "{col}" IS NULL OR "{col}" = \'\';'),
    ("Distinct Value Count for Column", 'SELECT COUNT(DISTINCT "{col}") AS "Distinct Values", COUNT(*) AS "Total Rows" FROM "{table}";'),
    ("Top 20 Most Frequent Values", 'SELECT "{col}", COUNT(*) AS "Count" FROM "{table}" GROUP BY "{col}" ORDER BY "Count" DESC LIMIT 20;'),
    ("Column Numeric Summary (Min, Max, Avg, Sum)", 'SELECT MIN(CAST("{col}" AS NUMERIC)) AS "Min", MAX(CAST("{col}" AS NUMERIC)) AS "Max", ROUND(AVG(CAST("{col}" AS NUMERIC)), 2) AS "Avg", ROUND(SUM(CAST("{col}" AS NUMERIC)), 2) AS "Sum" FROM "{table}";'),
    ("Sample First 50 Rows", 'SELECT * FROM "{table}" LIMIT 50;'),
    ("Count Total Rows in Table", 'SELECT COUNT(*) AS "Total Rows" FROM "{table}";'),
]

BASE_SQL_KEYWORDS = [
    ("SELECT", "SELECT "),
    ("WHERE", "WHERE "),
    ("GROUP BY", "GROUP BY "),
    ("ORDER BY", "ORDER BY "),
    ("HAVING", "HAVING "),
    ("LIMIT", "LIMIT "),
    ("LIKE", "LIKE '%${1}%'"),
    ("IN", "IN (${1})"),
    ("IS NULL", "IS NULL"),
    ("IS NOT NULL", "IS NOT NULL"),
    ("COUNT()", "COUNT(${1:*})"),
    ("SUM()", "SUM(${1})"),
    ("AVG()", "AVG(${1})"),
    ("MIN()", "MIN(${1})"),
    ("MAX()", "MAX(${1})"),
    ("ROUND()", "ROUND(${1}, ${2:2})"),
    ("COALESCE()", "COALESCE(${1}, ${2})"),
    ("CAST AS NUMERIC", "CAST(${1} AS NUMERIC)"),
    ("DISTINCT", "DISTINCT "),
    ("ASC", "ASC"),
    ("DESC", "DESC"),
    ("AND", "AND "),
    ("OR", "OR "),
    ("NOT", "NOT "),
    ("BETWEEN", "BETWEEN ${1} AND ${2}")
]


def _populate_session_column_types(session):
    """Populates `column_types` mapping `{table: {col: type}}` from SQLite PRAGMA table_info."""
    if not session:
        return {}
    conn = session.get("conn")
    tables = session.get("tables") or {}
    col_types = {}
    if conn and tables:
        q_lock = session.get("query_lock")
        try:
            for tname in tables:
                safe_t = str(tname).replace('"', '""')
                if q_lock:
                    with q_lock:
                        info = conn.execute(f'PRAGMA table_info("{safe_t}");').fetchall()
                else:
                    info = conn.execute(f'PRAGMA table_info("{safe_t}");').fetchall()
                col_types[tname] = {row[1]: (row[2] or "TEXT") for row in info if len(row) >= 3}
        except Exception:
            pass
    session["column_types"] = col_types
    return col_types


def _get_session_column_types(session):
    if not session:
        return {}
    if "column_types" in session and session["column_types"]:
        return session["column_types"]
    return _populate_session_column_types(session)


def _format_max_rows_label(limit):
    """Formats a max_result_rows integer into a compact toolbar label."""
    val = int(limit or 0)
    if val <= 0:
        return "∞"
    if val >= 1000000 and val % 1000000 == 0:
        return f"{val // 1000000}M"
    if val >= 1000 and val % 1000 == 0:
        return f"{val // 1000}k"
    return f"{val:,}"


def _has_explicit_top_level_limit(query):
    """Returns True if SQL contains an explicit LIMIT clause outside CTEs, subqueries, strings, or comments."""
    if not query or not isinstance(query, str):
        return False

    chars = []
    n = len(query)
    i = 0
    depth = 0
    while i < n:
        ch = query[i]
        nxt = query[i + 1] if i + 1 < n else ""

        if ch == "-" and nxt == "-":
            i += 2
            while i < n and query[i] != "\n":
                i += 1
            chars.append(" ")
            continue

        if ch == "/" and nxt == "*":
            end = query.find("*/", i + 2)
            i = (end + 2) if end != -1 else n
            chars.append(" ")
            continue

        if ch == "'":
            i += 1
            while i < n:
                if query[i] == "'":
                    if i + 1 < n and query[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            chars.append(" ")
            continue

        if ch == '"':
            i += 1
            while i < n:
                if query[i] == '"':
                    if i + 1 < n and query[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            chars.append(" ")
            continue

        if ch == "`":
            i += 1
            while i < n:
                if query[i] == "`":
                    if i + 1 < n and query[i + 1] == "`":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            chars.append(" ")
            continue

        if ch == "[":
            end = query.find("]", i + 1)
            i = (end + 1) if end != -1 else n
            chars.append(" ")
            continue

        if ch == "(":
            depth += 1
            chars.append(" ")
            i += 1
            continue

        if ch == ")":
            if depth > 0:
                depth -= 1
            chars.append(" ")
            i += 1
            continue

        if depth == 0:
            chars.append(ch)
        else:
            chars.append(" ")
        i += 1

    top_level_sql = "".join(chars)
    return bool(re.search(r"\bLIMIT\b", top_level_sql, re.IGNORECASE))


def _fetch_rows_bounded(cursor, settings, query=None, max_rows_override=None):
    """Fetches rows up to `max_result_rows`, override, or explicit top-level LIMIT, returning `(rows, was_truncated)`."""
    if not cursor or cursor.description is None:
        return [], False
    if max_rows_override is not None:
        max_rows = max(0, int(max_rows_override))
    elif settings.get("respect_explicit_sql_limit", True) and query and _has_explicit_top_level_limit(query):
        max_rows = 0
    else:
        max_rows = max(0, int(settings.get("max_result_rows", 50000) or 0))
    if max_rows > 0:
        rows = cursor.fetchmany(max_rows + 1)
        if len(rows) > max_rows:
            return rows[:max_rows], True
        return rows, False
    return cursor.fetchall(), False


def _execute_bounded_query(conn, q_lock, query, settings, max_rows_override=None, commit_mutating=False):
    """Executes SQL with optional lock and bounded fetch, returning `(headers, rows, was_truncated)`."""
    def _run():
        cursor = conn.cursor()
        cursor.execute(query)
        rows, was_truncated = _fetch_rows_bounded(
            cursor, settings, query=query, max_rows_override=max_rows_override
        )
        headers = [desc[0] for desc in cursor.description] if cursor.description else []
        if commit_mutating and is_mutating_sql(query):
            conn.commit()
        return headers, rows, was_truncated

    if q_lock:
        with q_lock:
            return _run()
    return _run()


# ==============================================================================
# Full DML Lazy Change Tracking, Atomic Scripts & In-Cache Undo
# ==============================================================================

def _escape_sql_ident(name):
    return '"' + str(name).replace('"', '""') + '"'


def _supports_sqlite_json_array(conn):
    try:
        conn.execute("SELECT json_array(1)").fetchone()
        return True
    except Exception:
        return False


def _ensure_change_tracking(session):
    """Lazily attach TEMP change-tracking log and triggers to `session['conn']` on first DML."""
    if not session or session.get("tracking_ready"):
        return
    conn = session.get("conn")
    if not conn:
        return

    use_json1 = _supports_sqlite_json_array(conn)
    if not use_json1:
        conn.create_function("_sil_pack_row", -1, lambda *args: json.dumps(list(args)))
        pack_fn = "_sil_pack_row"
    else:
        pack_fn = "json_array"

    conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS _sil_change_log ("
        "seq INTEGER PRIMARY KEY AUTOINCREMENT, "
        "update_id INTEGER NOT NULL, "
        "tbl TEXT NOT NULL, "
        "op TEXT NOT NULL, "
        "row_id INTEGER NOT NULL, "
        "old_vals TEXT, "
        "new_vals TEXT);"
    )
    conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS _sil_tracking_state ("
        "id INTEGER PRIMARY KEY CHECK (id = 1), "
        "active INTEGER NOT NULL, "
        "current_update_id INTEGER NOT NULL);"
    )
    conn.execute(
        "INSERT OR IGNORE INTO temp._sil_tracking_state (id, active, current_update_id) VALUES (1, 0, 0);"
    )

    tables = session.get("tables") or {}
    for tbl, cols in tables.items():
        if not cols:
            continue
        q_tbl = _escape_sql_ident(tbl)
        safe_tbl = re.sub(r"[^\w]", "_", str(tbl))
        tbl_lit = "'" + str(tbl).replace("'", "''") + "'"
        new_expr = pack_fn + "(" + ", ".join("NEW." + _escape_sql_ident(c) for c in cols) + ")"
        old_expr = pack_fn + "(" + ", ".join("OLD." + _escape_sql_ident(c) for c in cols) + ")"

        conn.execute(
            f"CREATE TEMP TRIGGER IF NOT EXISTS {_escape_sql_ident('_sil_trk_i_' + safe_tbl)} "
            f"AFTER INSERT ON {q_tbl} "
            f"WHEN (SELECT active FROM _sil_tracking_state WHERE id = 1) = 1 "
            f"BEGIN "
            f"INSERT INTO _sil_change_log (update_id, tbl, op, row_id, old_vals, new_vals) "
            f"VALUES ((SELECT current_update_id FROM _sil_tracking_state WHERE id = 1), "
            f"{tbl_lit}, 'I', NEW.rowid, NULL, {new_expr}); "
            f"END;"
        )
        conn.execute(
            f"CREATE TEMP TRIGGER IF NOT EXISTS {_escape_sql_ident('_sil_trk_u_' + safe_tbl)} "
            f"AFTER UPDATE ON {q_tbl} "
            f"WHEN (SELECT active FROM _sil_tracking_state WHERE id = 1) = 1 "
            f"BEGIN "
            f"INSERT INTO _sil_change_log (update_id, tbl, op, row_id, old_vals, new_vals) "
            f"VALUES ((SELECT current_update_id FROM _sil_tracking_state WHERE id = 1), "
            f"{tbl_lit}, 'U', NEW.rowid, {old_expr}, {new_expr}); "
            f"END;"
        )
        conn.execute(
            f"CREATE TEMP TRIGGER IF NOT EXISTS {_escape_sql_ident('_sil_trk_d_' + safe_tbl)} "
            f"AFTER DELETE ON {q_tbl} "
            f"WHEN (SELECT active FROM _sil_tracking_state WHERE id = 1) = 1 "
            f"BEGIN "
            f"INSERT INTO _sil_change_log (update_id, tbl, op, row_id, old_vals, new_vals) "
            f"VALUES ((SELECT current_update_id FROM _sil_tracking_state WHERE id = 1), "
            f"{tbl_lit}, 'D', OLD.rowid, {old_expr}, NULL); "
            f"END;"
        )

    conn.commit()
    session["tracking_ready"] = True
    session.setdefault("update_stack", [])
    session.setdefault("next_update_id", 1)
    session.setdefault("has_pending_updates", False)
    session.setdefault("pending_counts", {"inserted": 0, "updated": 0, "deleted": 0})
    session.setdefault("rowid_order", {})


def collect_pending_table_changes(session):
    """Collapse `_sil_change_log` rows per `(table, rowid)` into net `{tbl: {rowid: {op, old, new}}}`."""
    if not session or not session.get("tracking_ready"):
        return {}
    conn = session.get("conn")
    if not conn:
        return {}

    per_tbl = {}
    try:
        rows = conn.execute(
            "SELECT tbl, op, row_id, old_vals, new_vals FROM temp._sil_change_log ORDER BY seq ASC"
        ).fetchall()
    except Exception:
        return {}

    for tbl, op, row_id, old_raw, new_raw in rows:
        tmap = per_tbl.setdefault(tbl, {})
        cur = tmap.get(row_id)
        old_v = json.loads(old_raw) if old_raw is not None else None
        new_v = json.loads(new_raw) if new_raw is not None else None

        if op == "I":
            if cur is None:
                tmap[row_id] = {"op": "I", "old": None, "new": new_v}
            elif cur["op"] == "D":
                if cur["old"] == new_v:
                    del tmap[row_id]
                else:
                    tmap[row_id] = {"op": "U", "old": cur["old"], "new": new_v}
            else:
                tmap[row_id] = {"op": "I", "old": None, "new": new_v}
        elif op == "U":
            if cur is None:
                if old_v != new_v:
                    tmap[row_id] = {"op": "U", "old": old_v, "new": new_v}
            elif cur["op"] == "I":
                cur["new"] = new_v
            elif cur["op"] == "U":
                if cur["old"] == new_v:
                    del tmap[row_id]
                else:
                    cur["new"] = new_v
        elif op == "D":
            if cur is None:
                tmap[row_id] = {"op": "D", "old": old_v, "new": None}
            elif cur["op"] == "I":
                del tmap[row_id]
            elif cur["op"] == "U":
                tmap[row_id] = {"op": "D", "old": cur["old"], "new": None}

    return {tbl: tmap for tbl, tmap in per_tbl.items() if tmap}


def refresh_pending_summary(session):
    """Recompute pending counts and dirty flag on `session` from tracked SQLite deltas."""
    changes = collect_pending_table_changes(session)
    counts = {"inserted": 0, "updated": 0, "deleted": 0}
    for tmap in changes.values():
        for rec in tmap.values():
            op = rec.get("op")
            if op == "I":
                counts["inserted"] += 1
            elif op == "U":
                counts["updated"] += 1
            elif op == "D":
                counts["deleted"] += 1
    session["pending_counts"] = counts
    session["has_pending_updates"] = (counts["inserted"] + counts["updated"] + counts["deleted"]) > 0
    return counts


def format_pending_badge(counts):
    """Format pending update summary e.g. '~42 / -3 / +1'."""
    if not counts:
        return ""
    parts = []
    if counts.get("updated"):
        parts.append(f"~{counts['updated']:,}")
    if counts.get("deleted"):
        parts.append(f"-{counts['deleted']:,}")
    if counts.get("inserted"):
        parts.append(f"+{counts['inserted']:,}")
    return " / ".join(parts)


def execute_sql_with_tracking(session, query, settings, max_rows_override=None):
    """Execute single or multi-statement SQL with atomic rollback, bounded result fetch, and lazy DML tracking."""
    conn = session.get("conn")
    q_lock = session.get("query_lock")
    stmts = split_sql_statements(query)
    if not stmts:
        return {
            "headers": [],
            "rows": [],
            "was_truncated": False,
            "has_result_set": False,
            "is_dml": False,
            "affected_rows": 0,
            "verbs": [],
            "pending_counts": dict(session.get("pending_counts") or {"inserted": 0, "updated": 0, "deleted": 0}),
        }

    has_mut = any(classify_sql_statement(s) in _MUTATING_SQL_VERBS for s in stmts)

    def _run():
        if not has_mut and len(stmts) == 1:
            cursor = conn.cursor()
            cursor.execute(stmts[0])
            rows, was_truncated = _fetch_rows_bounded(
                cursor, settings, query=stmts[0], max_rows_override=max_rows_override
            )
            has_rs = cursor.description is not None
            headers = [desc[0] for desc in cursor.description] if has_rs else []
            return {
                "headers": headers,
                "rows": rows,
                "was_truncated": was_truncated,
                "has_result_set": has_rs,
                "is_dml": False,
                "affected_rows": 0,
                "verbs": [],
                "pending_counts": dict(session.get("pending_counts") or {"inserted": 0, "updated": 0, "deleted": 0}),
            }

        if not has_mut:
            last_headers = []
            last_rows = []
            last_trunc = False
            last_has_rs = False
            for stmt in stmts:
                cursor = conn.cursor()
                cursor.execute(stmt)
                if cursor.description is not None:
                    last_has_rs = True
                    last_headers = [desc[0] for desc in cursor.description]
                    last_rows, last_trunc = _fetch_rows_bounded(
                        cursor, settings, query=stmt, max_rows_override=max_rows_override
                    )
            return {
                "headers": last_headers,
                "rows": last_rows,
                "was_truncated": last_trunc,
                "has_result_set": last_has_rs,
                "is_dml": False,
                "affected_rows": 0,
                "verbs": [],
                "pending_counts": dict(session.get("pending_counts") or {"inserted": 0, "updated": 0, "deleted": 0}),
            }

        _ensure_change_tracking(session)
        uid = int(session.get("next_update_id", 1))
        session["next_update_id"] = uid + 1

        last_headers = []
        last_rows = []
        last_trunc = False
        last_has_rs = False
        total_affected = 0
        verbs = []

        conn.execute("SAVEPOINT _sil_script;")
        try:
            conn.execute(
                "UPDATE temp._sil_tracking_state SET active = 1, current_update_id = ? WHERE id = 1;",
                (uid,),
            )
            for stmt in stmts:
                v = classify_sql_statement(stmt)
                cursor = conn.cursor()
                cursor.execute(stmt)
                if cursor.description is not None:
                    last_has_rs = True
                    last_headers = [desc[0] for desc in cursor.description]
                    last_rows, last_trunc = _fetch_rows_bounded(
                        cursor, settings, query=stmt, max_rows_override=max_rows_override
                    )
                else:
                    last_has_rs = False
                    last_headers = []
                    last_rows = []
                    last_trunc = False
                if v in ("UPDATE", "DELETE", "INSERT", "REPLACE"):
                    verbs.append(v)
                    if cursor.rowcount is not None and cursor.rowcount >= 0:
                        total_affected += cursor.rowcount

            conn.execute("UPDATE temp._sil_tracking_state SET active = 0 WHERE id = 1;")
            conn.execute("RELEASE SAVEPOINT _sil_script;")
            logged_cnt = conn.execute(
                "SELECT COUNT(*) FROM temp._sil_change_log WHERE update_id = ?;",
                (uid,),
            ).fetchone()[0]
            conn.commit()
        except Exception:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT _sil_script;")
                conn.execute("RELEASE SAVEPOINT _sil_script;")
            except Exception:
                pass
            try:
                conn.execute("UPDATE temp._sil_tracking_state SET active = 0 WHERE id = 1;")
                conn.execute("DELETE FROM temp._sil_change_log WHERE update_id = ?;", (uid,))
                conn.commit()
            except Exception:
                pass
            raise

        if logged_cnt > 0:
            total_affected = max(total_affected, int(logged_cnt))
            session["update_stack"].append({
                "id": uid,
                "sql": query,
                "rowcount": total_affected,
                "verbs": verbs,
            })

        pending_counts = refresh_pending_summary(session)
        return {
            "headers": last_headers,
            "rows": last_rows,
            "was_truncated": last_trunc,
            "has_result_set": last_has_rs,
            "is_dml": True,
            "affected_rows": total_affected,
            "verbs": verbs,
            "pending_counts": pending_counts,
        }

    if q_lock:
        with q_lock:
            return _run()
    return _run()


def _revert_update_id_locked(conn, tables, update_id):
    """Reverse all logged operations for `update_id` in reverse sequence order (caller holds lock)."""
    conn.execute("UPDATE temp._sil_tracking_state SET active = 0 WHERE id = 1;")
    entries = conn.execute(
        "SELECT tbl, op, row_id, old_vals FROM temp._sil_change_log WHERE update_id = ? ORDER BY seq DESC;",
        (update_id,),
    ).fetchall()
    for tbl, op, row_id, old_raw in entries:
        cols = tables.get(tbl)
        if not cols:
            continue
        q_tbl = _escape_sql_ident(tbl)
        if op == "I":
            conn.execute(f"DELETE FROM {q_tbl} WHERE rowid = ?;", (row_id,))
        elif op == "D":
            old_vals = json.loads(old_raw) if old_raw is not None else [None] * len(cols)
            cols_sql = ", ".join(["rowid"] + [_escape_sql_ident(c) for c in cols])
            phs = ", ".join(["?"] * (len(cols) + 1))
            conn.execute(f"INSERT INTO {q_tbl} ({cols_sql}) VALUES ({phs});", [row_id] + list(old_vals))
        elif op == "U":
            old_vals = json.loads(old_raw) if old_raw is not None else [None] * len(cols)
            assigns = ", ".join(f"{_escape_sql_ident(c)} = ?" for c in cols)
            conn.execute(f"UPDATE {q_tbl} SET {assigns} WHERE rowid = ?;", list(old_vals) + [row_id])
    conn.execute("DELETE FROM temp._sil_change_log WHERE update_id = ?;", (update_id,))


def undo_last_update(session):
    """Revert the most recent SQL update in `session`, returning info dict or None."""
    if not session or not session.get("tracking_ready"):
        return None
    stack = session.get("update_stack") or []
    if not stack:
        return None
    conn = session.get("conn")
    q_lock = session.get("query_lock")
    tables = session.get("tables") or {}

    def _run():
        entry = stack.pop()
        _revert_update_id_locked(conn, tables, entry["id"])
        conn.commit()
        refresh_pending_summary(session)
        return entry

    if q_lock:
        with q_lock:
            return _run()
    return _run()


def discard_all_updates(session):
    """Revert all pending SQL updates in `session` back to clean ingested state."""
    if not session or not session.get("tracking_ready"):
        return 0
    stack = session.get("update_stack") or []
    if not stack:
        return 0
    conn = session.get("conn")
    q_lock = session.get("query_lock")
    tables = session.get("tables") or {}

    def _run():
        reverted_batches = len(stack)
        while stack:
            entry = stack.pop()
            _revert_update_id_locked(conn, tables, entry["id"])
        conn.execute("DELETE FROM temp._sil_change_log;")
        conn.commit()
        refresh_pending_summary(session)
        return reverted_batches

    if q_lock:
        with q_lock:
            return _run()
    return _run()


# ==============================================================================
# Surgical SIL / CSV / TSV Write-Back & Unified Diff Engine
# ==============================================================================

def _parse_sil_tuple_field_spans(source_text, tuple_start, tuple_end):
    """Return list of `(val_start, val_end, was_quoted)` for every field inside a single `(...)` tuple."""
    spans = []
    i = tuple_start + 1
    end_limit = tuple_end - 1
    slot_start = i

    while i <= end_limit:
        # Walk one slot up to top-level ',' or end_limit ')'
        in_sq = False
        in_dq = False
        was_quoted = False
        p = slot_start
        while p < end_limit:
            ch = source_text[p]
            if in_sq:
                if ch == "'":
                    if p + 1 < end_limit and source_text[p + 1] == "'":
                        p += 2
                        continue
                    in_sq = False
                p += 1
            elif in_dq:
                if ch == '"':
                    if p + 1 < end_limit and source_text[p + 1] == '"':
                        p += 2
                        continue
                    in_dq = False
                p += 1
            else:
                if ch == "'":
                    in_sq = True
                    was_quoted = True
                    p += 1
                elif ch == '"':
                    in_dq = True
                    p += 1
                elif ch == ",":
                    break
                else:
                    p += 1

        # Trim outer whitespace around value token inside [slot_start, p)
        vs = slot_start
        ve = p
        while vs < ve and source_text[vs].isspace():
            vs += 1
        while ve > vs and source_text[ve - 1].isspace():
            ve -= 1
        spans.append((vs, ve, was_quoted))

        if p >= end_limit:
            break
        slot_start = p + 1
        i = slot_start

    return spans


def _format_sil_field_value(val, prefer_quoted=False):
    """Format a Python value as a valid SIL tuple literal."""
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "'1'" if (prefer_quoted and val) else ("'0'" if prefer_quoted else ("1" if val else "0"))
    if isinstance(val, (int, float)):
        if prefer_quoted:
            return "'" + str(val).replace("'", "''") + "'"
        return str(val)
    return "'" + str(val).replace("'", "''") + "'"


def scan_sil_tables_with_spans(source_text):
    """Locate each SIL `CREATE VIEW ... VALUES` section and record exact byte spans for every tuple."""
    tables = {}
    if not source_text:
        return tables

    n = len(source_text)
    view_re = re.compile(
        r"CREATE\s+VIEW\s+(\w+)\s+AS\s+SELECT\s+([^;]+?)\s+FROM\b",
        re.IGNORECASE,
    )
    values_re = re.compile(r"\bVALUES\b", re.IGNORECASE)
    directive_line_re = re.compile(r"^[ \t]*(?:@|CREATE\s+VIEW\b)", re.IGNORECASE)

    pos = 0
    while pos < n:
        m_view = view_re.search(source_text, pos)
        if not m_view:
            break
        # Ignore matches on `--` or `#` comment lines
        ls = source_text.rfind("\n", 0, m_view.start()) + 1
        line_prefix = source_text[ls:m_view.start()].lstrip()
        if line_prefix.startswith("--") or line_prefix.startswith("#"):
            nl = source_text.find("\n", m_view.start())
            pos = (nl + 1) if nl != -1 else n
            continue

        m_val = values_re.search(source_text, m_view.end())
        if not m_val:
            pos = m_view.end()
            continue

        table_name = m_view.group(1).strip()
        cols = [c.strip().strip("\"'[]").upper() for c in m_view.group(2).split(",") if c.strip()]
        col_count = len(cols)
        col_quoted = [False] * col_count
        tuples = []

        p = m_val.end()
        # Advance values_end to right after optional trailing whitespace + newline on VALUES line
        ve_nl = source_text.find("\n", p)
        if ve_nl != -1 and source_text[p:ve_nl].strip() == "":
            values_end = ve_nl + 1
        else:
            values_end = p

        in_sq = False
        in_dq = False
        depth = 0
        tuple_start = -1
        while p < n:
            ch = source_text[p]
            if in_sq:
                if ch == "'":
                    if p + 1 < n and source_text[p + 1] == "'":
                        p += 2
                        continue
                    in_sq = False
                p += 1
                continue
            if in_dq:
                if ch == '"':
                    if p + 1 < n and source_text[p + 1] == '"':
                        p += 2
                        continue
                    in_dq = False
                p += 1
                continue

            if depth == 0:
                if ch.isspace():
                    p += 1
                    continue
                at_line_start = (p == 0 or source_text[p - 1] == "\n")
                if not at_line_start:
                    prev_nl = source_text.rfind("\n", 0, p) + 1
                    at_line_start = source_text[prev_nl:p].strip() == ""
                if at_line_start and (source_text.startswith("--", p) or source_text.startswith("#", p)):
                    nl = source_text.find("\n", p)
                    p = (nl + 1) if nl != -1 else n
                    continue
                if at_line_start and directive_line_re.match(source_text[p:p + 64]):
                    break
                if ch == ";":
                    p += 1
                    break
                if ch == ")":
                    # Closing paren of @CREATE(...)
                    p += 1
                    continue
                if ch == "(":
                    depth = 1
                    tuple_start = p
                    p += 1
                    continue
                p += 1
            else:
                if ch == "'":
                    in_sq = True
                elif ch == '"':
                    in_dq = True
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        tuple_end = p + 1
                        # Inspect line prefix and trailing comma / semicolon
                        t_ls = source_text.rfind("\n", 0, tuple_start) + 1
                        own_line = source_text[t_ls:tuple_start].strip() == ""
                        indent = source_text[t_ls:tuple_start] if own_line else ""
                        line_start = t_ls if own_line else tuple_start

                        after = tuple_end
                        while after < n and source_text[after] in (" ", "\t"):
                            after += 1
                        comma_pos = None
                        semi_pos = None
                        term_end = tuple_end
                        if after < n and source_text[after] == ",":
                            comma_pos = after
                            term_end = after + 1
                        elif after < n and source_text[after] == ";":
                            semi_pos = after
                            term_end = after + 1

                        # Compute line_end if tuple is on its own line and ends cleanly before \n
                        line_end = term_end
                        ends_on_own_line = False
                        if own_line:
                            tail_check = term_end
                            while tail_check < n and source_text[tail_check] in (" ", "\t", "\r"):
                                tail_check += 1
                            if tail_check < n and source_text[tail_check] == "\n":
                                ends_on_own_line = True
                                line_end = tail_check + 1
                            elif tail_check == n:
                                ends_on_own_line = True
                                line_end = n

                        f_spans = _parse_sil_tuple_field_spans(source_text, tuple_start, tuple_end)
                        for idx_c, (_, _, is_q) in enumerate(f_spans):
                            if idx_c < col_count and is_q:
                                col_quoted[idx_c] = True

                        tuples.append({
                            "line_start": line_start,
                            "tuple_start": tuple_start,
                            "tuple_end": tuple_end,
                            "comma_pos": comma_pos,
                            "semi_pos": semi_pos,
                            "term_end": term_end,
                            "line_end": line_end,
                            "own_line": own_line,
                            "ends_on_own_line": ends_on_own_line,
                            "indent": indent,
                            "field_spans": f_spans,
                        })
                        p = tuple_end
                        continue
                p += 1

        tables[table_name] = {
            "cols": cols,
            "col_quoted": col_quoted,
            "values_end": values_end,
            "tuples": tuples,
        }
        pos = p

    return tables


def _values_equal_for_patch(old_val, new_val):
    if old_val is None and new_val is None:
        return True
    if type(old_val) is bool or type(new_val) is bool:
        return old_val is new_val
    return old_val == new_val and type(old_val) is type(new_val)


def apply_surgical_sil_updates(source_text, table_changes, rowid_order_map=None):
    """Apply net `{tbl: {rowid: {op, old, new}}}` surgically to SIL text, keeping untouched bytes identical."""
    if not table_changes:
        return source_text, []

    scanned = scan_sil_tables_with_spans(source_text)
    edits = []  # (start, end, replacement)
    nl_seq = "\r\n" if "\r\n" in source_text else "\n"

    for tbl, row_ops in table_changes.items():
        info = scanned.get(tbl)
        if not info:
            continue
        tuples = info["tuples"]
        cols = info["cols"]
        col_quoted = info["col_quoted"]
        order_list = (rowid_order_map or {}).get(tbl)

        if order_list is not None:
            rid_to_idx = {rid: idx for idx, rid in enumerate(order_list)}
        else:
            rid_to_idx = None

        def _get_idx(rid):
            if rid_to_idx is not None:
                return rid_to_idx.get(rid)
            return rid - 1

        deleted_idxs = set()
        inserted_recs = []
        updated_recs = {}  # idx -> rec

        for rid, rec in sorted(row_ops.items()):
            op = rec.get("op")
            if op == "I":
                inserted_recs.append((rid, rec))
            elif op == "D":
                t_idx = _get_idx(rid)
                if t_idx is not None and 0 <= t_idx < len(tuples):
                    deleted_idxs.add(t_idx)
            elif op == "U":
                t_idx = _get_idx(rid)
                if t_idx is not None and 0 <= t_idx < len(tuples):
                    updated_recs[t_idx] = rec

        surviving_idxs = [i for i in range(len(tuples)) if i not in deleted_idxs]
        last_surviving_idx = surviving_idxs[-1] if surviving_idxs else None

        # 1. Column-level updates on surviving tuples
        for t_idx, rec in updated_recs.items():
            if t_idx in deleted_idxs:
                continue
            tmeta = tuples[t_idx]
            f_spans = tmeta["field_spans"]
            old_vals = rec.get("old") or []
            new_vals = rec.get("new") or []
            for c_idx in range(min(len(new_vals), len(f_spans))):
                ov = old_vals[c_idx] if c_idx < len(old_vals) else None
                nv = new_vals[c_idx]
                if not _values_equal_for_patch(ov, nv):
                    vs, ve, was_q = f_spans[c_idx]
                    pref_q = was_q or (c_idx < len(col_quoted) and col_quoted[c_idx])
                    edits.append((vs, ve, _format_sil_field_value(nv, prefer_quoted=pref_q)))

        # 2. Deleted tuples
        for t_idx in deleted_idxs:
            tmeta = tuples[t_idx]
            if tmeta["own_line"] and tmeta["ends_on_own_line"]:
                edits.append((tmeta["line_start"], tmeta["line_end"], ""))
            elif t_idx > 0 and tuples[t_idx - 1].get("comma_pos") is not None and t_idx == len(tuples) - 1:
                edits.append((tuples[t_idx - 1]["comma_pos"], tmeta["tuple_end"], ""))
            else:
                edits.append((tmeta["tuple_start"], tmeta["term_end"], ""))

        # If final surviving tuple previously had a comma (because trailing tuple(s) were deleted) AND no inserts follow:
        if last_surviving_idx is not None and not inserted_recs:
            last_meta = tuples[last_surviving_idx]
            if last_meta.get("comma_pos") is not None and last_surviving_idx < len(tuples) - 1:
                edits.append((last_meta["comma_pos"], last_meta["comma_pos"] + 1, ""))

        # 3. Inserted tuples
        if inserted_recs:
            sample_indent = tuples[0]["indent"] if tuples else "  "
            fmt_rows = []
            for idx_ins, (_, rec) in enumerate(inserted_recs):
                vals = rec.get("new") or []
                parts = []
                for c_idx in range(len(cols)):
                    val = vals[c_idx] if c_idx < len(vals) else None
                    pref_q = c_idx < len(col_quoted) and col_quoted[c_idx]
                    parts.append(_format_sil_field_value(val, prefer_quoted=pref_q))
                suffix = "," if idx_ins < len(inserted_recs) - 1 else ""
                fmt_rows.append(f"{sample_indent}(" + ", ".join(parts) + f"){suffix}")

            if last_surviving_idx is not None:
                last_meta = tuples[last_surviving_idx]
                if last_meta.get("comma_pos") is not None:
                    # Wait: already has comma, insert right after comma line if own line else after comma
                    insert_pt = last_meta["line_end"] if last_meta["ends_on_own_line"] else (last_meta["comma_pos"] + 1)
                    prefix_sep = "" if last_meta["ends_on_own_line"] else nl_seq
                    trailing_nl = nl_seq if last_meta["ends_on_own_line"] else ""
                    edits.append((insert_pt, insert_pt, prefix_sep + nl_seq.join(fmt_rows) + trailing_nl))
                else:
                    # Add comma right after ')' of final surviving tuple, then newline + inserted tuples
                    edits.append((last_meta["tuple_end"], last_meta["tuple_end"], "," + nl_seq + nl_seq.join(fmt_rows)))
            else:
                # Table had 0 surviving tuples; append after values_end
                edits.append((info["values_end"], info["values_end"], nl_seq.join(fmt_rows) + nl_seq))

    patched = _apply_offset_edits(source_text, edits)
    hunks = _compute_line_diff_hunks(source_text, patched)
    return patched, hunks


def _apply_offset_edits(text, edits):
    """Apply non-overlapping `(start, end, replacement)` edits in reverse offset order."""
    if not edits:
        return text
    ordered = sorted(edits, key=lambda e: (e[0], e[1]), reverse=True)
    parts = []
    cursor = len(text)
    for start, end, repl in ordered:
        if end > cursor:
            end = cursor
        if start > end:
            start = end
        parts.append(text[end:cursor])
        parts.append(repl)
        cursor = start
    parts.append(text[:cursor])
    parts.reverse()
    return "".join(parts)


def scan_csv_rows_with_spans(source_text, delimiter=","):
    """Locate header end offset and exact character spans for each CSV/TSV data row, skipping `#`/`--` comments."""
    if not source_text:
        return {"header_end": 0, "rows": []}

    pos = 0
    header_seen = False
    header_end = 0
    rows = []

    raw_lines = source_text.splitlines(True)
    idx = 0
    n_lines = len(raw_lines)
    while idx < n_lines:
        line = raw_lines[idx]
        line_start = pos
        stripped = line.strip()

        if not stripped or stripped.startswith("#") or stripped.startswith("--"):
            pos += len(line)
            idx += 1
            continue

        # Collect multi-line quoted CSV record if quotes are unbalanced
        buf = [line]
        pos += len(line)
        idx += 1
        quote_cnt = line.count('"')
        while (quote_cnt % 2 == 1) and idx < n_lines:
            nxt = raw_lines[idx]
            buf.append(nxt)
            quote_cnt += nxt.count('"')
            pos += len(nxt)
            idx += 1

        rec_text = "".join(buf)
        if not header_seen:
            header_seen = True
            header_end = pos
            continue

        nl = ""
        if rec_text.endswith("\r\n"):
            nl = "\r\n"
        elif rec_text.endswith("\n"):
            nl = "\n"

        rows.append({
            "start": line_start,
            "end": pos,
            "newline": nl,
            "raw": rec_text,
        })

    return {"header_end": header_end, "rows": rows}


def _format_csv_record(vals, delimiter=","):
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="")
    writer.writerow(["" if v is None else v for v in vals])
    return buf.getvalue()


def apply_surgical_csv_updates(source_text, table_changes, delimiter=",", rowid_order_map=None):
    """Apply net updates surgically to CSV/TSV text while preserving comment headers and untouched rows."""
    if not table_changes:
        return source_text, []

    scanned = scan_csv_rows_with_spans(source_text, delimiter=delimiter)
    row_metas = scanned["rows"]
    header_end = scanned["header_end"]
    nl_seq = "\r\n" if "\r\n" in source_text else "\n"
    edits = []

    # CSV/TSV sessions contain a single table (e.g. DATA or <name>_SUB)
    for tbl, row_ops in table_changes.items():
        order_list = (rowid_order_map or {}).get(tbl)
        rid_to_idx = {rid: idx for idx, rid in enumerate(order_list)} if order_list is not None else None

        def _get_idx(rid):
            return rid_to_idx.get(rid) if rid_to_idx is not None else (rid - 1)

        deleted_idxs = set()
        inserted_recs = []
        updated_recs = {}

        for rid, rec in sorted(row_ops.items()):
            op = rec.get("op")
            if op == "I":
                inserted_recs.append((rid, rec))
            elif op == "D":
                r_idx = _get_idx(rid)
                if r_idx is not None and 0 <= r_idx < len(row_metas):
                    deleted_idxs.add(r_idx)
            elif op == "U":
                r_idx = _get_idx(rid)
                if r_idx is not None and 0 <= r_idx < len(row_metas):
                    updated_recs[r_idx] = rec

        surviving_idxs = [i for i in range(len(row_metas)) if i not in deleted_idxs]
        last_surviving_idx = surviving_idxs[-1] if surviving_idxs else None

        for r_idx, rec in updated_recs.items():
            if r_idx in deleted_idxs:
                continue
            rmeta = row_metas[r_idx]
            new_line = _format_csv_record(rec.get("new") or [], delimiter=delimiter) + rmeta["newline"]
            edits.append((rmeta["start"], rmeta["end"], new_line))

        for r_idx in deleted_idxs:
            rmeta = row_metas[r_idx]
            edits.append((rmeta["start"], rmeta["end"], ""))

        if inserted_recs:
            ins_lines = [_format_csv_record(rec.get("new") or [], delimiter=delimiter) for _, rec in inserted_recs]
            if last_surviving_idx is not None:
                last_meta = row_metas[last_surviving_idx]
                prefix = "" if last_meta["newline"] else nl_seq
                tail = last_meta["newline"] or nl_seq
                edits.append((last_meta["end"], last_meta["end"], prefix + nl_seq.join(ins_lines) + tail))
            else:
                edits.append((header_end, header_end, nl_seq.join(ins_lines) + nl_seq))

    patched = _apply_offset_edits(source_text, edits)
    hunks = _compute_line_diff_hunks(source_text, patched)
    return patched, hunks


def _compute_line_diff_hunks(before_text, after_text, max_hunks=500):
    """Return bounded unified diff hunks `[(line_no_or_hdr, hunk_lines)]` using difflib."""
    import difflib
    b_lines = before_text.splitlines()
    a_lines = after_text.splitlines()
    diff_lines = list(difflib.unified_diff(b_lines, a_lines, fromfile="Source Buffer", tofile="Updated Buffer", n=2, lineterm=""))
    if len(diff_lines) > max_hunks * 6:
        kept = diff_lines[:max_hunks * 6]
        kept.append(f"... ({len(diff_lines) - len(kept)} additional diff lines truncated for preview) ...")
        return kept
    return diff_lines


def build_patched_source_text(source_text, session, settings=None):
    """Compute surgically patched file text, summary counts, and unified diff text for pending updates."""
    changes = collect_pending_table_changes(session)
    counts = refresh_pending_summary(session)
    if not changes:
        return source_text, counts, ""

    is_sil = bool(session.get("is_sil", True))
    rowid_order_map = session.get("rowid_order") or {}

    if is_sil:
        patched, diff_lines = apply_surgical_sil_updates(source_text, changes, rowid_order_map=rowid_order_map)
    else:
        src_view = session.get("source_view")
        tab_name = str(session.get("source_view_name") or "")
        if not tab_name and src_view and src_view.is_valid():
            tab_name = src_view.name() or src_view.file_name() or ""
        first_data = ""
        for raw_ln in source_text.splitlines():
            s = raw_ln.strip()
            if s and not s.startswith("#") and not s.startswith("--"):
                first_data = raw_ln
                break
        if "\t" in first_data and "," not in first_data or "Results.tsv" in tab_name or tab_name.lower().endswith(".tsv"):
            delim = "\t"
        else:
            delim = (settings.get("export_delimiter", ",") if settings else ",") or ","
        patched, diff_lines = apply_surgical_csv_updates(
            source_text, changes, delimiter=delim, rowid_order_map=rowid_order_map
        )

    diff_text = "\n".join(diff_lines) + ("\n" if diff_lines else "")
    return patched, counts, diff_text


def record_query_history(query, async_save=True, store_path=None):
    """Adds executed query to persistent history (deduplicated, newest first)."""
    q = query.strip()
    if not q:
        return
    _ensure_query_store_loaded(store_path=store_path)
    settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    max_hist = int(settings.get("query_history_max", 50) or 50)
    if q in QUERY_HISTORY:
        QUERY_HISTORY.remove(q)
    QUERY_HISTORY.insert(0, q)
    if max_hist > 0 and len(QUERY_HISTORY) > max_hist:
        del QUERY_HISTORY[max_hist:]

    if settings.get("persist_query_history", True):
        hist_snap = list(QUERY_HISTORY)
        saved_snap = list(SAVED_QUERIES)
        if async_save:
            threading.Thread(
                target=_save_query_store,
                args=(hist_snap, saved_snap, store_path),
                daemon=True,
            ).start()
        else:
            _save_query_store(hist_snap, saved_snap, store_path=store_path)


def format_as_markdown_table(headers, rows):
    """Formats headers and rows into an aligned GitHub Flavored Markdown table."""
    if not headers:
        return ""
    col_count = len(headers)
    clean_headers = [str(h).replace("|", "\\|").replace("\n", " ").strip() for h in headers]

    col_widths = [max(3, len(h)) for h in clean_headers]
    clean_rows = []
    for r in rows:
        row_vals = []
        for c in range(col_count):
            v = r[c] if c < len(r) else ""
            if v is None:
                s = ""
            else:
                s = str(v).replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>").strip()
            row_vals.append(s)
            col_widths[c] = max(col_widths[c], len(s))
        clean_rows.append(row_vals)

    header_line = "| " + " | ".join(h.ljust(col_widths[c]) for c, h in enumerate(clean_headers)) + " |"
    sep_line = "| " + " | ".join("-" * col_widths[c] for c in range(col_count)) + " |"

    lines = [header_line, sep_line]
    for row in clean_rows:
        lines.append("| " + " | ".join(val.ljust(col_widths[c]) for c, val in enumerate(row)) + " |")

    return "\n".join(lines) + "\n"


def format_as_sil_dump(table_name, headers, rows):
    """Formats query results as a valid @CREATE(CREATE VIEW ... VALUES (...);) SIL dump."""
    safe_table = re.sub(r'[^\w]', '_', str(table_name or "DATA"))
    cols_list = ", ".join(str(h) for h in (headers or []))
    header_line = f"@CREATE(CREATE VIEW {safe_table} AS SELECT {cols_list} FROM {safe_table} VALUES"
    if not rows:
        return header_line + "\n);\n"

    def _fmt_sil_val(v):
        if v is None:
            return "NULL"
        if isinstance(v, bool):
            return "1" if v else "0"
        if isinstance(v, (int, float)):
            return str(v)
        escaped = str(v).replace("'", "''")
        return f"'{escaped}'"

    tuple_lines = []
    col_count = len(headers) if headers else (len(rows[0]) if rows else 0)
    total = len(rows)
    for idx, r in enumerate(rows):
        vals = [_fmt_sil_val(r[c] if c < len(r) else None) for c in range(col_count)]
        suffix = ");" if idx == total - 1 else "),"
        tuple_lines.append("  (" + ", ".join(vals) + suffix)

    return header_line + "\n" + "\n".join(tuple_lines) + "\n"


def format_as_json(table_name, headers, rows, elapsed, query=None, include_query=False, include_meta=True, truncated=False):
    """Formats query results as valid JSON array (or object when query/metadata embedding is enabled)."""
    col_count = len(headers)
    records = [
        {headers[c]: (row[c] if c < len(row) else None) for c in range(col_count)}
        for row in rows
    ]
    if include_query and query and str(query).strip():
        payload = {}
        if include_meta:
            payload["table"] = table_name
            payload["row_count"] = len(rows)
            payload["elapsed_ms"] = elapsed
            if truncated:
                payload["truncated"] = True
        payload["query"] = str(query).strip()
        payload["rows"] = records
        return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    return json.dumps(records, indent=2, ensure_ascii=False) + "\n"


def _format_query_output_block(fmt, table_name, row_count, elapsed, query, include_meta=True, truncated=False):
    """Formats the SQL query and optional execution metadata for CSV, TSV, Markdown, or SIL output."""
    clean_q = (query or "").strip()
    if not clean_q:
        return ""

    trunc_tag = " | TRUNCATED" if truncated else ""

    if fmt == "markdown":
        parts = []
        if include_meta:
            parts.append(f"> **Table:** `{table_name}` | **Rows:** {row_count}{trunc_tag} | **Elapsed:** {elapsed} ms")
            parts.append("")
        parts.append("```sql")
        parts.append(clean_q)
        parts.append("```")
        return "\n".join(parts) + "\n"

    prefix = "--" if fmt == "sil" else "#"
    lines = []
    if include_meta:
        lines.append(f"{prefix} Table: {table_name} | Rows: {row_count}{trunc_tag} | Elapsed: {elapsed} ms")
    q_lines = clean_q.splitlines()
    lines.append(f"{prefix} Query: {q_lines[0]}")
    for ql in q_lines[1:]:
        lines.append(f"{prefix}        {ql}")
    return "\n".join(lines) + "\n"


class SilReplaceBufferContentCommand(sublime_plugin.TextCommand):
    """Safely replaces the entire buffer content with an active edit token."""

    def run(self, edit, content="", cursor_to_end=False, scroll_to_top=False):
        was_ro = self.view.is_read_only()
        if was_ro:
            self.view.set_read_only(False)
        self.view.replace(edit, sublime.Region(0, self.view.size()), content)
        if was_ro:
            self.view.set_read_only(True)

        if cursor_to_end:
            end_pt = self.view.size()
            self.view.sel().clear()
            self.view.sel().add(sublime.Region(end_pt, end_pt))
            self.view.show(end_pt)
        elif scroll_to_top:
            self.view.sel().clear()
            self.view.sel().add(sublime.Region(0, 0))
            self.view.set_viewport_position((0, 0), False)


def export_query_results(
    window,
    table_name,
    headers,
    rows,
    elapsed,
    query_name="Results",
    query=None,
    source_view_id=None,
    reuse_tab=None,
    truncated=False,
):
    """Exports SQL query results in CSV, Markdown, TSV, JSON, or SIL format based on user settings."""
    settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    fmt = settings.get("default_result_format", "csv").strip().lower()
    if fmt not in ("csv", "markdown", "tsv", "json", "sil"):
        fmt = "csv"

    raw_placement = settings.get("query_output_placement", "header")
    if isinstance(raw_placement, bool):
        placement = "header" if raw_placement else "none"
    else:
        placement = str(raw_placement or "none").strip().lower()
        if placement not in ("header", "footer", "none"):
            placement = "header"

    include_meta = bool(settings.get("query_output_include_metadata", True))
    query_block = ""
    if fmt != "json" and placement != "none" and query and str(query).strip():
        query_block = _format_query_output_block(
            fmt, table_name, len(rows), elapsed, str(query),
            include_meta=include_meta, truncated=truncated,
        )

    if fmt == "markdown":
        target_name = f"{table_name} {query_name}.md"
        table_body = format_as_markdown_table(headers, rows)
        if query_block and placement == "header":
            content = query_block + "\n" + table_body
        elif query_block and placement == "footer":
            content = table_body + "\n" + query_block
        else:
            content = table_body
    elif fmt == "json":
        target_name = f"{table_name} {query_name}.json"
        content = format_as_json(
            table_name,
            headers,
            rows,
            elapsed,
            query=query,
            include_query=(placement != "none" and bool(query and str(query).strip())),
            include_meta=include_meta,
            truncated=truncated,
        )
    elif fmt == "sil":
        target_name = f"{table_name} {query_name}.sil"
        sil_body = format_as_sil_dump(table_name, headers, rows)
        if query_block and placement == "header":
            content = query_block + sil_body
        elif query_block and placement == "footer":
            content = sil_body + query_block
        else:
            content = sil_body
    else:
        ext = "tsv" if fmt == "tsv" else "csv"
        target_name = f"{table_name} {query_name}.{ext}"
        delimiter = "\t" if fmt == "tsv" else settings.get("export_delimiter", ",")
        output_buffer = io.StringIO()
        writer = csv.writer(output_buffer, delimiter=delimiter, lineterminator="\n")
        writer.writerow(headers)
        writer.writerows(rows)
        csv_body = output_buffer.getvalue()

        if query_block and placement == "header":
            content = query_block + csv_body
        elif query_block and placement == "footer":
            content = csv_body + query_block
        else:
            content = csv_body

    if reuse_tab is None:
        should_reuse = bool(settings.get("reuse_results_tab", True)) and (source_view_id is not None)
    else:
        should_reuse = bool(reuse_tab) and (source_view_id is not None)

    target_view = None
    if should_reuse:
        for v in window.views():
            try:
                if (
                    v.is_valid()
                    and v.is_scratch()
                    and not v.file_name()
                    and v.settings().get("sil_results_source_id") == source_view_id
                    and v.settings().get("sil_results_format") == fmt
                    and v.settings().get("sil_results_query_name") == query_name
                ):
                    target_view = v
                    break
            except Exception:
                continue

    trunc_note = " (truncated)" if truncated else ""

    if target_view is not None:
        t_settings = target_view.settings()
        if source_view_id is not None:
            t_settings.set("sil_results_source_id", source_view_id)
        t_settings.set("sil_results_last_query", str(query or "").strip())
        t_settings.set("sil_results_table_name", str(table_name or "DATA"))
        t_settings.set("sil_results_truncated", bool(truncated))
        target_view.set_name(target_name)
        target_view.run_command("sil_replace_buffer_content", {"content": content, "scroll_to_top": True})
        window.focus_view(target_view)
        sublime.status_message(f"Rapscallion Tools: SIL - {len(rows)} rows{trunc_note} returned in {elapsed}ms.")
        return target_view

    new_view = window.new_file()
    new_view.set_scratch(True)
    new_view.set_name(target_name)
    r_settings = new_view.settings()
    if source_view_id is not None:
        r_settings.set("sil_results_source_id", source_view_id)
    r_settings.set("sil_results_format", fmt)
    r_settings.set("sil_results_query_name", query_name)
    r_settings.set("sil_results_last_query", str(query or "").strip())
    r_settings.set("sil_results_table_name", str(table_name or "DATA"))
    r_settings.set("sil_results_truncated", bool(truncated))

    if fmt == "markdown":
        syntax_candidates = [
            "Packages/Markdown/Markdown.sublime-syntax",
            "Packages/Markdown/MultiMarkdown.sublime-syntax"
        ]
        assigned = False
        for cand in syntax_candidates:
            if cand and sublime.find_resources(cand.split("/")[-1]):
                try:
                    new_view.assign_syntax(cand)
                    assigned = True
                    break
                except Exception:
                    continue
        if not assigned:
            try:
                new_view.assign_syntax("scope:text.html.markdown")
            except Exception:
                pass
    elif fmt == "json":
        try:
            new_view.assign_syntax("Packages/JSON/JSON.sublime-syntax")
        except Exception:
            try:
                new_view.assign_syntax("scope:source.json")
            except Exception:
                pass
    elif fmt == "sil":
        try:
            new_view.assign_syntax("Packages/RapscallionSILTools/SIL (Rainbow).sublime-syntax")
        except Exception:
            try:
                new_view.assign_syntax("scope:text.rainbow.sil")
            except Exception:
                pass
    else:
        preferred = settings.get("preferred_csv_syntax", "").strip()
        syntax_candidates = []
        if preferred and fmt != "tsv":
            syntax_candidates.append(preferred)

        if fmt == "tsv":
            syntax_candidates.extend([
                "Packages/RapscallionSILTools/TSV (Rainbow).sublime-syntax",
                preferred,
                "Packages/RapscallionSILTools/CSV (Rainbow).sublime-syntax",
            ])
        else:
            syntax_candidates.extend([
                "Packages/RapscallionSILTools/CSV (Rainbow).sublime-syntax",
                "Packages/rainbow_csv/pregenerated_grammars/CSV (Rainbow).sublime-syntax",
                "Packages/Rainbow CSV/CSV (Rainbow).sublime-syntax",
                "Packages/CSV/CSV.sublime-syntax",
            ])

        assigned = False
        for candidate in syntax_candidates:
            if candidate and (
                candidate == preferred
                or candidate.startswith("Packages/RapscallionSILTools/")
                or sublime.find_resources(candidate.split("/")[-1])
            ):
                try:
                    new_view.assign_syntax(candidate)
                    assigned = True
                    break
                except Exception:
                    continue

        if not assigned:
            try:
                new_view.assign_syntax("scope:text.tsv" if fmt == "tsv" else "scope:text.csv")
            except Exception:
                pass

    new_view.run_command("append", {"characters": content})
    sublime.status_message(f"Rapscallion Tools: SIL - {len(rows)} rows{trunc_note} returned in {elapsed}ms.")
    return new_view


def extract_row_tokens(line_str, delimiter=None):
    """Extracts raw token strings and their character spans (start, end, text) on a line."""
    lstripped = line_str.lstrip()
    delim = delimiter or ","

    if lstripped.startswith('('):
        open_paren = line_str.find('(')
        close_paren = line_str.rfind(')')
        content_start = open_paren + 1
        content_end = close_paren if close_paren != -1 else len(line_str)
        inside = line_str[content_start:content_end]

        spans = []
        token_start = 0
        in_squote = False
        in_dquote = False
        i = 0
        length = len(inside)
        while i < length:
            ch = inside[i]
            if in_squote:
                if ch == "'" and i + 1 < length and inside[i + 1] == "'":
                    i += 2
                    continue
                elif ch == "'":
                    in_squote = False
                i += 1
                continue
            if in_dquote:
                if ch == '"' and i + 1 < length and inside[i + 1] == '"':
                    i += 2
                    continue
                elif ch == '"':
                    in_dquote = False
                i += 1
                continue
            if ch == "'":
                in_squote = True
                i += 1
            elif ch == '"':
                in_dquote = True
                i += 1
            elif ch == ',':
                raw_tok = inside[token_start:i].strip()
                spans.append((content_start + token_start, content_start + i, raw_tok))
                token_start = i + 1
                i += 1
            else:
                i += 1
        raw_tok = inside[token_start:].strip()
        spans.append((content_start + token_start, content_start + len(inside), raw_tok))
        return spans
    else:
        spans = []
        token_start = 0
        in_quotes = False
        i = 0
        length = len(line_str)
        while i < length:
            ch = line_str[i]
            if ch == '"':
                if in_quotes and i + 1 < length and line_str[i + 1] == '"':
                    i += 2
                    continue
                in_quotes = not in_quotes
            elif ch == delim and not in_quotes:
                raw_tok = line_str[token_start:i].strip()
                spans.append((token_start, i, raw_tok))
                token_start = i + 1
            i += 1
        raw_tok = line_str[token_start:].strip()
        spans.append((token_start, len(line_str), raw_tok))
        return spans


# ==============================================================================
# Progress Indicator (Animated Spinner)
# ==============================================================================

class SilProgressIndicator:
    """High-visibility progress banner/popup/panel + status bar indicator with cancellation."""

    def __init__(self, view, label="Processing", settings=None, banner_view=None):
        self.view = view
        self.label = label
        self.step = 0
        self.is_running = False
        self.spinner = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]

        if settings is None:
            settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        self.mode = str(settings.get("progress_display_mode", "panel") or "panel").strip().lower()
        if self.mode not in ("banner", "popup", "panel", "status_bar"):
            self.mode = "panel"
        self.delay_ms = max(0, int(settings.get("progress_show_delay_ms", 200) or 0))
        self.completion_toast_ms = max(0, int(settings.get("progress_completion_toast_ms", 1500) or 0))

        self.banner_view = banner_view if banner_view is not None else self._resolve_banner_view(view)
        self._lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.table = ""
        self.rows = 0
        self.pct = None
        self.detail = ""
        self._start_time = time.monotonic()
        self._visual_shown = False
        self._popup_shown = False
        self._panel_view = None
        self._dismiss_token = 0

    def _resolve_banner_view(self, view):
        if not view or not view.is_valid():
            return view
        if not view.settings().get("is_sil_query_bar"):
            return view
        src_id = view.settings().get("sil_source_view_id")
        if src_id:
            try:
                for w in sublime.windows():
                    for v in w.views():
                        if v.id() == src_id and v.is_valid():
                            return v
            except Exception:
                pass
        return view

    def start(self):
        self._start_time = time.monotonic()
        self.is_running = True
        self._animate()

    def update(self, table=None, rows=None, pct=None, detail=None):
        """Thread-safe progress state update from background workers."""
        with self._lock:
            if table is not None:
                self.table = str(table)
            if rows is not None:
                self.rows = int(rows)
            if pct is not None:
                self.pct = max(0, min(100, int(pct)))
            if detail is not None:
                self.detail = str(detail)

    def cancel(self):
        self.cancel_event.set()
        with self._lock:
            self.detail = "Cancelling..."
        if self.mode in ("banner", "popup", "panel") and self._visual_shown:
            sublime.set_timeout(lambda: self._render_visual(), 0)

    def is_cancelled(self):
        return self.cancel_event.is_set()

    def elapsed_seconds(self):
        return max(0.0, time.monotonic() - self._start_time)

    def _snapshot(self):
        with self._lock:
            return self.table, self.rows, self.pct, self.detail

    def _build_status_text(self):
        frame = self.spinner[self.step % len(self.spinner)]
        table, rows, pct, detail = self._snapshot()
        parts = [f"{frame} {self.label}"]
        if table:
            parts.append(f"— {table}")
        if rows > 0:
            parts.append(f": {rows:,} rows")
        if pct is not None:
            parts.append(f"({pct}%)")
        if detail:
            parts.append(f"[{detail}]")
        parts.append(f"· {self.elapsed_seconds():.1f}s")
        return " ".join(parts)

    def _build_progress_html(self, done=False, summary="", cancelled=False):
        table, rows, pct, detail = self._snapshot()
        elapsed = self.elapsed_seconds()

        if cancelled:
            accent = "var(--yellowish)"
            title_txt = html.escape(f"⏹ {self.label} Cancelled")
            meta_html = '<span class="stats">Aborted cleanly.</span>'
            action_html = '<a class="btn" href="dismiss">[Dismiss]</a>'
        elif done:
            accent = "var(--greenish)"
            title_txt = html.escape("✓ SIL Ready")
            meta_html = f'<span class="stats">{html.escape(summary or f"{rows:,} rows in {elapsed:.1f}s")}</span>'
            action_html = '<a class="btn" href="dismiss">[Dismiss]</a>'
        else:
            accent = "var(--bluish)"
            frame = self.spinner[self.step % len(self.spinner)]
            title_txt = html.escape(f"{frame} {self.label}" + (f" — {table}" if table else ""))
            width = 24
            if pct is not None:
                filled = max(0, min(width, int(round((pct / 100.0) * width))))
                fill_txt = "&nbsp;" * filled
                empty_txt = "&nbsp;" * (width - filled)
                bar_html = (
                    '<span class="bar-track">'
                    + (f'<span class="bar-fill">{fill_txt}</span>' if filled else "")
                    + (f'<span class="bar-empty">{empty_txt}</span>' if filled < width else "")
                    + '</span>'
                )
                pct_str = f"{pct}%"
            else:
                pos = self.step % width
                pulse_cells = set((pos + offset) % width for offset in range(5))
                segs = []
                for idx in range(width):
                    cls = "bar-fill" if idx in pulse_cells else "bar-empty"
                    segs.append(f'<span class="{cls}">&nbsp;</span>')
                bar_html = '<span class="bar-track">' + "".join(segs) + '</span>'
                pct_str = "…"
            rows_str = f"{rows:,} rows" if rows > 0 else (detail or "Parsing...")
            stats_txt = html.escape(f"{pct_str}  ·  {rows_str}  ·  {elapsed:.1f}s")
            meta_html = f'{bar_html} <span class="stats">{stats_txt}</span>'
            if self.is_cancelled():
                action_html = '<span class="muted">Cancelling…</span>'
            else:
                action_html = '<a class="cancel" href="cancel">[Cancel]</a>'

        return (
            f'<body><style>'
            f'body {{ margin: 0; padding: 3px 2px; font-family: system-ui, sans-serif; }}'
            f'.card {{'
            f'  background-color: color(var(--background) blend(var(--foreground) 91%));'
            f'  border-left: 4px solid {accent};'
            f'  border-radius: 3px;'
            f'  padding: 6px 12px;'
            f'  color: var(--foreground);'
            f'}}'
            f'.title {{ font-weight: bold; color: {accent}; font-size: 0.96rem; }}'
            f'.meta {{ margin-top: 4px; font-size: 0.88rem; }}'
            f'.bar-track {{ font-family: monospace; font-size: 0.78rem; margin-right: 8px; }}'
            f'.bar-fill {{ background-color: {accent}; }}'
            f'.bar-empty {{ background-color: color(var(--foreground) alpha(0.16)); }}'
            f'.stats {{ font-family: monospace; font-size: 0.88rem; }}'
            f'.cancel {{ color: var(--redish); text-decoration: none; font-weight: bold; margin-left: 12px; }}'
            f'.btn {{ color: var(--bluish); text-decoration: none; margin-left: 12px; }}'
            f'.muted {{ color: color(var(--foreground) alpha(0.65)); margin-left: 12px; }}'
            f'</style>'
            f'<div class="card">'
            f'<div class="title">{title_txt} {action_html}</div>'
            f'<div class="meta">{meta_html}</div>'
            f'</div></body>'
        )

    def _on_navigate(self, href):
        if href == "cancel":
            self.cancel()
        elif href == "dismiss":
            self._dismiss_token += 1
            self._clear_visual()

    def _anchor_region(self, target_view):
        try:
            if hasattr(target_view, "visible_region"):
                vis = target_view.visible_region()
                line_reg = target_view.line(vis.a)
                return sublime.Region(line_reg.a, line_reg.a)
        except Exception:
            pass
        return sublime.Region(0, 0)

    def _render_visual(self, done=False, summary="", cancelled=False):
        target = self.banner_view if (self.banner_view and self.banner_view.is_valid()) else self.view
        if not target or not target.is_valid():
            return

        if self.mode == "banner":
            vid = target.id()
            pset = SIL_PROGRESS_PHANTOMS.get(vid)
            if pset is None:
                pset = sublime.PhantomSet(target, "sil_progress_banner")
                SIL_PROGRESS_PHANTOMS[vid] = pset
            html_str = self._build_progress_html(done=done, summary=summary, cancelled=cancelled)
            anchor = self._anchor_region(target)
            layout = getattr(sublime, "LAYOUT_BLOCK", 1)
            pset.update([sublime.Phantom(anchor, html_str, layout, on_navigate=self._on_navigate)])
        elif self.mode == "popup":
            html_str = self._build_progress_html(done=done, summary=summary, cancelled=cancelled)
            if self._popup_shown and hasattr(target, "is_popup_visible") and target.is_popup_visible() and hasattr(target, "update_popup"):
                target.update_popup(html_str)
            else:
                target.show_popup(
                    html_str,
                    flags=0,
                    location=-1,
                    max_width=640,
                    on_navigate=self._on_navigate,
                )
                self._popup_shown = True
        elif self.mode == "panel":
            win = target.window() or sublime.active_window()
            if not win or not win.is_valid():
                return
            if win.active_panel() == f"output.{QUERY_BAR_PANEL_NAME}":
                return
            panel_v = win.find_output_panel(SIL_PROGRESS_PANEL_NAME)
            if panel_v is None:
                panel_v = win.create_output_panel(SIL_PROGRESS_PANEL_NAME)
            if panel_v and panel_v.is_valid():
                p_settings = panel_v.settings()
                if not p_settings.get("sil_progress_panel_configured"):
                    p_settings.set("sil_progress_panel_configured", True)
                    p_settings.set("gutter", False)
                    p_settings.set("line_numbers", False)
                    p_settings.set("word_wrap", False)
                    p_settings.set("highlight_line", False)
                    p_settings.set("scroll_past_end", False)
                    panel_v.set_scratch(True)
                    panel_v.set_read_only(True)
                self._panel_view = panel_v
                if win.active_panel() != f"output.{SIL_PROGRESS_PANEL_NAME}":
                    win.run_command("show_panel", {"panel": f"output.{SIL_PROGRESS_PANEL_NAME}"})
                pvid = panel_v.id()
                pset = SIL_PROGRESS_PHANTOMS.get(pvid)
                if pset is None:
                    pset = sublime.PhantomSet(panel_v, "sil_progress_panel_card")
                    SIL_PROGRESS_PHANTOMS[pvid] = pset
                html_str = self._build_progress_html(done=done, summary=summary, cancelled=cancelled)
                layout = getattr(sublime, "LAYOUT_INLINE", 1)
                pset.update([sublime.Phantom(sublime.Region(0, 0), html_str, layout, on_navigate=self._on_navigate)])

    def _clear_visual(self):
        target = self.banner_view if (self.banner_view and self.banner_view.is_valid()) else self.view
        if target and target.is_valid():
            vid = target.id()
            pset = SIL_PROGRESS_PHANTOMS.get(vid)
            if pset is not None:
                try:
                    pset.update([])
                except Exception:
                    pass
            if self._popup_shown:
                try:
                    if hasattr(target, "hide_popup"):
                        target.hide_popup()
                except Exception:
                    pass
                self._popup_shown = False
        if self._panel_view and self._panel_view.is_valid():
            pset_p = SIL_PROGRESS_PHANTOMS.get(self._panel_view.id())
            if pset_p is not None:
                try:
                    pset_p.update([])
                except Exception:
                    pass
        if self.mode == "panel":
            try:
                win = (
                    (self._panel_view.window() if self._panel_view and self._panel_view.is_valid() else None)
                    or (target.window() if target and target.is_valid() else None)
                )
                if win and win.is_valid() and win.active_panel() == f"output.{SIL_PROGRESS_PANEL_NAME}":
                    win.run_command("hide_panel", {"panel": f"output.{SIL_PROGRESS_PANEL_NAME}"})
            except Exception:
                pass

    def _animate(self):
        if not self.is_running or not self.view or not self.view.is_valid():
            return
        self.view.set_status("sil_query_progress", self._build_status_text())
        if self.mode != "status_bar" and (self.elapsed_seconds() * 1000.0) >= self.delay_ms:
            self._visual_shown = True
            self._render_visual()
        self.step += 1
        sublime.set_timeout(self._animate, 100)

    def stop(self, final_msg="", summary="", cancelled=False, error=False):
        self.is_running = False
        if self.view and self.view.is_valid():
            self.view.erase_status("sil_query_progress")

        if (
            self._visual_shown
            and not cancelled
            and not error
            and self.completion_toast_ms > 0
            and self.mode in ("banner", "popup", "panel")
        ):
            self._dismiss_token += 1
            tok = self._dismiss_token
            self._render_visual(done=True, summary=summary)

            def _auto_dismiss():
                if self._dismiss_token == tok:
                    self._clear_visual()

            sublime.set_timeout(_auto_dismiss, self.completion_toast_ms)
        else:
            self._clear_visual()

        if final_msg:
            sublime.status_message(final_msg)


# ==============================================================================
# Stateful Lexer & Type Inference
# ==============================================================================

def parse_sil_tuples(chunk, expected_col_count):
    """
    Parses a block of SQL tuples like:
    ('val1', 'val2', 123, , 'val with , comma', 'escaped ''quote'''),
    Yields list of cleaned Python values (str, int, float, or None).
    """
    length = len(chunk)
    i = 0
    while i < length:
        while i < length and chunk[i] != '(':
            i += 1
        if i >= length:
            break
        i += 1

        row = []
        current_token = []
        is_quoted = False
        in_squote = False
        in_dquote = False

        while i < length:
            ch = chunk[i]

            if in_squote:
                next_q = chunk.find("'", i)
                if next_q == -1:
                    current_token.append(chunk[i:])
                    i = length
                    continue
                if next_q > i:
                    current_token.append(chunk[i:next_q])
                if next_q + 1 < length and chunk[next_q + 1] == "'":
                    current_token.append("'")
                    i = next_q + 2
                    continue
                in_squote = False
                i = next_q + 1
                continue

            if in_dquote:
                next_q = chunk.find('"', i)
                if next_q == -1:
                    current_token.append(chunk[i:])
                    i = length
                    continue
                if next_q > i:
                    current_token.append(chunk[i:next_q])
                if next_q + 1 < length and chunk[next_q + 1] == '"':
                    current_token.append('"')
                    i = next_q + 2
                    continue
                in_dquote = False
                i = next_q + 1
                continue

            if ch == "'":
                in_squote = True
                is_quoted = True
                i += 1
            elif ch == '"':
                in_dquote = True
                is_quoted = True
                i += 1
            elif ch == ',':
                raw = "".join(current_token).strip()
                if not raw and not is_quoted:
                    row.append(None)
                elif raw.upper() == 'NULL' and not is_quoted:
                    row.append(None)
                else:
                    row.append(raw)
                current_token = []
                is_quoted = False
                i += 1
            elif ch == ')':
                raw = "".join(current_token).strip()
                if not raw and not is_quoted and len(row) < expected_col_count:
                    row.append(None)
                elif raw.upper() == 'NULL' and not is_quoted:
                    row.append(None)
                elif raw or is_quoted:
                    row.append(raw)
                i += 1
                break
            elif ch in ('\r', '\n'):
                i += 1
            else:
                current_token.append(ch)
                i += 1

        if row:
            while len(row) < expected_col_count:
                row.append(None)
            yield row


def _has_leading_zero_int(val_str):
    """Return True for multi-digit integer literals with leading zeros like '00123' or '-05'."""
    if not val_str:
        return False
    if val_str[0] == "0" and len(val_str) > 1 and val_str[1].isdigit():
        return True
    if val_str.startswith("-0") and len(val_str) > 2 and val_str[2].isdigit():
        return True
    return False


def infer_column_types(cols, rows, sample_size=100):
    """Inspects sample rows to infer INTEGER, REAL, or TEXT column types (preserving leading zeros as TEXT)."""
    sample = rows[:sample_size]
    types = []
    int_re = re.compile(r'^-?\d+$')
    real_re = re.compile(r'^-?\d+\.\d+$')

    for col_idx in range(len(cols)):
        values = [r[col_idx] for r in sample if r[col_idx] is not None and str(r[col_idx]).strip() != '']
        if not values:
            types.append("TEXT")
            continue

        str_vals = [str(v).strip() for v in values]
        if any(_has_leading_zero_int(sv) for sv in str_vals):
            types.append("TEXT")
            continue

        is_int = all(int_re.match(sv) for sv in str_vals)
        if is_int:
            types.append("INTEGER")
            continue

        is_real = all(real_re.match(sv) or int_re.match(sv) for sv in str_vals)
        if is_real:
            types.append("REAL")
            continue

        types.append("TEXT")

    return types


# ==============================================================================
# Auto-Completions Listener for SQL Query Input Panel & Scratchpad
# ==============================================================================

class SilSqliteCompletionListener(sublime_plugin.EventListener):
    def on_query_completions(self, view, prefix, locations):
        try:
            is_panel = view.settings().get("is_sil_sql_panel", False)
            is_scratch = view.settings().get("is_sil_scratchpad", False)
            if not is_panel and not is_scratch:
                return None

            source_id = view.settings().get("sil_source_view_id")
            active_tbl = view.settings().get("sil_table_name")

            session = None
            if source_id is not None:
                with _CACHE_LOCK:
                    cand = SIL_DB_CACHE.get(source_id)
                    if cand and cand.get("tables"):
                        session = cand

            if session:
                tables_map = session.get("tables", {})
                table_names = list(tables_map.keys())
                tbl = active_tbl if active_tbl in tables_map else (session.get("table_name") or (table_names[0] if table_names else "DATA"))
                columns = tables_map.get(tbl, [])
                col_types_map = _get_session_column_types(session)
            else:
                tbl = active_tbl or ACTIVE_COMPLETIONS.get("table", "DATA")
                table_names = ACTIVE_COMPLETIONS.get("tables", [tbl])
                columns = ACTIVE_COMPLETIONS.get("columns", [])
                col_types_map = ACTIVE_COMPLETIONS.get("column_types", {})
                tables_map = {tbl: columns}

            items = []

            for t in table_names:
                items.append(
                    sublime.CompletionItem(
                        trigger=t,
                        annotation="Table",
                        completion=t,
                        kind=sublime.KIND_TYPE
                    )
                )

            from_snippet = f"FROM ${{1:{tbl}}} "
            items.append(
                sublime.CompletionItem.snippet_completion(
                    trigger="FROM",
                    snippet=from_snippet,
                    annotation="SQL",
                    kind=sublime.KIND_KEYWORD
                )
            )

            active_types = col_types_map.get(tbl, {})
            for col in columns:
                ctype = active_types.get(col)
                ann = f"Col ({ctype})" if ctype else "Column"
                items.append(
                    sublime.CompletionItem(
                        trigger=col,
                        annotation=ann,
                        completion=col,
                        kind=sublime.KIND_VARIABLE
                    )
                )

            # Secondary tables' qualified columns for multi-table SIL dumps
            if len(table_names) > 1:
                for other_t in table_names:
                    if other_t == tbl:
                        continue
                    other_types = col_types_map.get(other_t, {})
                    for col in tables_map.get(other_t, []):
                        ctype = other_types.get(col)
                        ann = f"{other_t} ({ctype})" if ctype else other_t
                        items.append(
                            sublime.CompletionItem(
                                trigger=f"{other_t}.{col}",
                                annotation=ann,
                                completion=f"{other_t}.{col}",
                                kind=sublime.KIND_VARIABLE
                            )
                        )

            for trigger, snippet in BASE_SQL_KEYWORDS:
                is_func = trigger.endswith("()")
                items.append(
                    sublime.CompletionItem.snippet_completion(
                        trigger=trigger,
                        snippet=snippet,
                        annotation="SQL Func" if is_func else "SQL",
                        kind=sublime.KIND_FUNCTION if is_func else sublime.KIND_KEYWORD
                    )
                )

            return sublime.CompletionList(
                items,
                sublime.INHIBIT_WORD_COMPLETIONS | sublime.INHIBIT_EXPLICIT_COMPLETIONS
            )
        except Exception as e:
            print(f"[Rapscallion Tools: SIL] Error in on_query_completions: {e}")
            return None

    def on_modified_async(self, view):
        try:
            if not view.settings().get("is_sil_sql_panel"):
                return
            if view.settings().get("sil_suppress_autocomplete_once"):
                view.settings().erase("sil_suppress_autocomplete_once")
                return

            sel = view.sel()
            if not sel:
                return

            pt = sel[0].b
            if pt == 0:
                return
            if view.settings().get("is_sil_query_bar") and pt <= 1:
                return
            if view.match_selector(max(0, pt - 1), "comment") or view.match_selector(pt, "comment"):
                return

            text_before = view.substr(sublime.Region(max(0, pt - 5), pt))
            prev_char = text_before[-1]

            should_trigger = (
                prev_char.isalnum()
                or prev_char == "_"
                or text_before.upper().endswith("FROM ")
            )

            if should_trigger:
                view.run_command("auto_complete", {
                    "disable_auto_insert": True,
                    "api_completions_only": True,
                    "next_completion_if_showing": False,
                    "auto_complete_commit_on_tab": True
                })
        except Exception as e:
            print(f"[Rapscallion Tools: SIL] Error in on_modified_async: {e}")


# ==============================================================================
# Shared SQLite Ingestion Engine
# ==============================================================================

def ingest_view_data(view, settings, progress=None, stats=None):
    """Parses active SIL or CSV view and populates an in-memory SQLite database."""
    file_name = view.file_name() or ""
    tab_name = view.name() or ""
    syntax = view.settings().get("syntax", "")
    sample = view.substr(sublime.Region(0, min(view.size(), 2048))).strip()

    is_sil = (
        "SIL" in syntax
        or file_name.lower().endswith(".sil")
        or sample.upper().startswith("@CREATE(")
        or "CREATE VIEW" in sample.upper()
    )
    is_csv = (
        "CSV" in syntax
        or file_name.lower().endswith((".csv", ".tsv"))
        or "Results.csv" in tab_name
        or "Results.tsv" in tab_name
        or "Results.md" in tab_name
    )

    if not is_sil and not is_csv:
        return None, None, None

    eff_stats = stats if isinstance(stats, dict) else {"rows": 0}
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.execute("PRAGMA synchronous = OFF;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA cache_size = -64000;")
    use_disk = bool(
        file_name
        and not view.is_dirty()
        and view.size() > 5 * 1024 * 1024
        and os.path.isfile(file_name)
    )

    try:
        if use_disk:
            total_bytes = os.path.getsize(file_name)
            with open(file_name, "r", encoding="utf-8", errors="replace") as raw_stream:
                stream = _CountingTextStream(raw_stream, total_size=total_bytes)
                parsed_tables = (
                    _ingest_sil_stream(conn, stream, settings, progress=progress, stats=eff_stats)
                    if is_sil
                    else _ingest_csv_stream(conn, stream, tab_name, settings, progress=progress, stats=eff_stats)
                )
        else:
            raw_text = view.substr(sublime.Region(0, view.size()))
            stream = _CountingTextStream(io.StringIO(raw_text), total_size=len(raw_text))
            parsed_tables = (
                _ingest_sil_stream(conn, stream, settings, progress=progress, stats=eff_stats)
                if is_sil
                else _ingest_csv_stream(conn, stream, tab_name, settings, progress=progress, stats=eff_stats)
            )
    except SilIngestionCancelled:
        _close_conn_safe(conn)
        raise

    return conn, parsed_tables, is_sil


def extract_headers_fast(view):
    """Quickly extracts table name and column headers from the head of a SIL or CSV view."""
    syntax = view.settings().get("syntax", "")
    file_name = view.file_name() or ""
    tab_name = view.name() or ""

    head_size = min(view.size(), 262144)
    head_text = view.substr(sublime.Region(0, head_size))
    sample_upper = head_text[:2048].strip().upper()

    is_sil = (
        "SIL" in syntax
        or file_name.lower().endswith(".sil")
        or sample_upper.startswith("@CREATE(")
        or "CREATE VIEW" in sample_upper
    )
    is_csv = (
        "CSV" in syntax
        or file_name.lower().endswith((".csv", ".tsv"))
        or "Results.csv" in tab_name
        or "Results.tsv" in tab_name
        or "Results.md" in tab_name
    )

    if not is_sil and not is_csv:
        return None

    if is_sil:
        view_pattern = re.compile(
            r'CREATE\s+VIEW\s+(\w+)\s+AS\s+SELECT\s+([^;]+?)\s+FROM\b',
            re.IGNORECASE
        )
        parsed = {}
        for m in view_pattern.finditer(head_text):
            tname = m.group(1).strip()
            cols = [c.strip().strip("\"'[]").upper() for c in m.group(2).split(",") if c.strip()]
            if tname and cols and tname not in parsed:
                parsed[tname] = cols
        return parsed or None

    # CSV fast header (skip leading # / -- comment lines and blank lines)
    first_line = ""
    for candidate_line in head_text.splitlines():
        s = candidate_line.strip()
        if s and not s.startswith("#") and not s.startswith("--"):
            first_line = candidate_line
            break
    if not first_line:
        return None
    header = next(csv.reader([first_line]), None)
    if not header:
        return None

    if "Results." in tab_name:
        base_name = re.sub(r'\s+Results\.(csv|md)$', '', tab_name, flags=re.IGNORECASE).strip()
        table_name = (base_name + "_SUB") if base_name else "DATA"
    else:
        table_name = "DATA"

    seen_counts = {}
    cols = []
    for i, h in enumerate(header):
        raw_name = h.strip().strip('"').strip("'")
        if not raw_name:
            raw_name = f"COL_{i + 1}"
        cleaned = re.sub(r'[^\w]', '_', raw_name)
        if not cleaned or cleaned[0].isdigit():
            cleaned = f"COL_{cleaned}"
        if cleaned in seen_counts:
            seen_counts[cleaned] += 1
            final_name = f"{cleaned}_{seen_counts[cleaned]}"
        else:
            seen_counts[cleaned] = 1
            final_name = cleaned
        cols.append(final_name.upper())

    return {table_name: cols} if cols else None


def _convert_row(row, col_types, col_count):
    row_len = len(row)
    conv_row = []
    for idx in range(col_count):
        val = row[idx] if idx < row_len else None
        ctype = col_types[idx]
        if val is None or val == "":
            conv_row.append(None)
        elif ctype == "INTEGER":
            try:
                conv_row.append(int(val))
            except ValueError:
                conv_row.append(val)
        elif ctype == "REAL":
            try:
                conv_row.append(float(val))
            except ValueError:
                conv_row.append(val)
        else:
            conv_row.append(val)
    return conv_row


def _create_and_populate_table(cursor, table_name, cols, rows_iter, settings, progress=None, stream=None, stats=None):
    if progress and progress.is_cancelled():
        raise SilIngestionCancelled("Ingestion cancelled by user.")

    sample_size = settings.get("type_inference_sample_size", 100)
    peek_count = sample_size if sample_size > 0 else 1
    sample_rows = list(itertools.islice(rows_iter, peek_count))
    if not sample_rows:
        return False

    col_types = infer_column_types(cols, sample_rows, sample_size) if sample_size > 0 else ["TEXT"] * len(cols)
    cols_def = ", ".join([f'"{c}" {t}' for c, t in zip(cols, col_types)])
    cursor.execute(f'CREATE TABLE "{table_name}" ({cols_def});')

    placeholders = ", ".join(["?"] * len(cols))
    insert_sql = f'INSERT INTO "{table_name}" VALUES ({placeholders})'
    batch_size = settings.get("ingestion_batch_size", 5000)
    col_count = len(cols)

    all_rows = itertools.chain(sample_rows, rows_iter)
    while True:
        if progress and progress.is_cancelled():
            raise SilIngestionCancelled("Ingestion cancelled by user.")
        batch = list(itertools.islice(all_rows, batch_size))
        if not batch:
            break
        converted_batch = [_convert_row(row, col_types, col_count) for row in batch]
        cursor.executemany(insert_sql, converted_batch)
        if stats is not None:
            stats["rows"] = int(stats.get("rows") or 0) + len(converted_batch)
            total_rows = stats["rows"]
        else:
            total_rows = None
        if progress:
            pct = stream.progress_pct() if (stream is not None and hasattr(stream, "progress_pct")) else None
            progress.update(table=table_name, rows=total_rows, pct=pct)

    return True


def _iter_sil_section_rows(initial_tail, text_stream, expected_col_count, pushback, progress=None):
    """Streams SIL tuple rows from text_stream until the next directive or EOF."""
    directive_re = re.compile(r'^\s*(@|CREATE\s+VIEW\b)', re.IGNORECASE)
    buf = [initial_tail] if initial_tail else []
    line_count = 0

    for line in text_stream:
        if progress and progress.is_cancelled():
            raise SilIngestionCancelled("Ingestion cancelled by user.")
        if directive_re.match(line):
            pushback.append(line)
            break
        buf.append(line)
        line_count += 1
        if line_count >= 2000 and line.rstrip().endswith(("),", ");", ")")):
            yield from parse_sil_tuples("".join(buf), expected_col_count)
            buf.clear()
            line_count = 0

    if buf:
        yield from parse_sil_tuples("".join(buf), expected_col_count)


def _ingest_sil_stream(conn, text_stream, settings, progress=None, stats=None):
    cursor = conn.cursor()
    parsed = {}

    view_pattern = re.compile(
        r'CREATE\s+VIEW\s+(\w+)\s+AS\s+SELECT\s+([^;]+?)\s+FROM\b',
        re.IGNORECASE
    )
    values_pattern = re.compile(r'\bVALUES\b', re.IGNORECASE)
    multi_behavior = settings.get("multi_table_behavior", "prompt")

    pushback = []
    header_buf = []

    def _next_line():
        if pushback:
            return pushback.pop(0)
        return next(text_stream, None)

    while True:
        if progress and progress.is_cancelled():
            raise SilIngestionCancelled("Ingestion cancelled by user.")
        line = _next_line()
        if line is None:
            break

        if not header_buf:
            s_line = line.strip()
            if s_line.startswith("--") or s_line.startswith("#") or "CREATE" not in line.upper():
                continue

        header_buf.append(line)
        header_text = "".join(header_buf)
        match = view_pattern.search(header_text)
        if not match:
            if len(header_buf) > 500:
                header_buf.clear()
            continue

        val_match = values_pattern.search(header_text, match.end())
        if not val_match:
            continue

        table_name = match.group(1).strip()
        raw_cols = [c.strip().strip("\"'[]").upper() for c in match.group(2).split(',') if c.strip()]
        tail = header_text[val_match.end():]
        header_buf.clear()

        if "(" not in tail:
            # Scan forward until the opening '(' of the first tuple or a directive
            pre_buf = [tail]
            found_paren = False
            while True:
                if progress and progress.is_cancelled():
                    raise SilIngestionCancelled("Ingestion cancelled by user.")
                nxt = _next_line()
                if nxt is None:
                    break
                if re.match(r'^\s*(@|CREATE\s+VIEW\b)', nxt, re.IGNORECASE):
                    pushback.append(nxt)
                    break
                pre_buf.append(nxt)
                if "(" in nxt:
                    found_paren = True
                    break
            if not found_paren:
                continue
            tail = "".join(pre_buf)

        if progress:
            progress.update(table=table_name)
        rows_iter = _iter_sil_section_rows(tail, text_stream, len(raw_cols), pushback, progress=progress)
        if _create_and_populate_table(cursor, table_name, raw_cols, rows_iter, settings, progress=progress, stream=text_stream, stats=stats):
            parsed[table_name] = raw_cols
            if multi_behavior == "first":
                break

    conn.commit()
    return parsed


def _iter_csv_non_comment_lines(text_stream):
    """Yields non-empty CSV lines from text_stream, skipping `#` and `--` comment lines."""
    for line in text_stream:
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("--"):
            continue
        yield line


def _ingest_csv_stream(conn, text_stream, tab_name, settings, progress=None, stats=None):
    if "Results." in tab_name:
        base_name = re.sub(r'(?:^|\s+)Results\.(csv|tsv|md)$', '', tab_name, flags=re.IGNORECASE).strip()
        table_name = (base_name + "_SUB") if base_name else "DATA"
    else:
        table_name = "DATA"

    line_iter = _iter_csv_non_comment_lines(text_stream)
    first_line = next(line_iter, None)
    if first_line is None:
        return {}
    delim = "\t" if ("\t" in first_line and "," not in first_line) or "Results.tsv" in tab_name else ","
    reader = csv.reader(itertools.chain([first_line], line_iter), delimiter=delim)
    header = next(reader, None)
    if not header:
        return {}

    seen_counts = {}
    cols = []
    for i, h in enumerate(header):
        raw_name = h.strip().strip('"').strip("'")
        if not raw_name:
            raw_name = f"COL_{i + 1}"
        cleaned = re.sub(r'[^\w]', '_', raw_name)
        if not cleaned or cleaned[0].isdigit():
            cleaned = f"COL_{cleaned}"

        if cleaned in seen_counts:
            seen_counts[cleaned] += 1
            final_name = f"{cleaned}_{seen_counts[cleaned]}"
        else:
            seen_counts[cleaned] = 1
            final_name = cleaned
        cols.append(final_name.upper())

    if progress:
        progress.update(table=table_name)
    if not _create_and_populate_table(conn.cursor(), table_name, cols, reader, settings, progress=progress, stream=text_stream, stats=stats):
        return {}

    conn.commit()
    return {table_name: cols}


# ==============================================================================
# Feature: Interactive SQLite Query Command (Alt + Q)
# ==============================================================================

class SilSqliteQueryCommand(sublime_plugin.TextCommand):
    last_query = None
    last_table = None

    def is_visible(self):
        return is_sil_or_csv_view(self.view)

    def is_enabled(self):
        return is_sil_or_csv_view(self.view) and self.view.size() > 0

    def run(self, edit, initial_query=None, table_name=None, auto_run=False):
        sample = self.view.substr(sublime.Region(0, min(self.view.size(), 2048))).strip()
        if not sample:
            sublime.status_message("Rapscallion Tools: SIL - Buffer is empty.")
            return

        override = None
        if initial_query is not None or table_name is not None or auto_run:
            override = {
                "initial_query": initial_query,
                "table_name": table_name,
                "auto_run": bool(auto_run),
            }

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")

        # Fast-path: if already cached and up-to-date, open the query panel immediately (0 ms wait)
        cached_session = get_cached_session(self.view, settings)
        if cached_session is not None:
            sublime.status_message("Rapscallion Tools: SIL - Using cached SQLite ingestion.")
            self._handle_ready_session(cached_session, settings, override=override)
            return

        is_async = settings.get("async_ingestion", True)
        progress = SilProgressIndicator(self.view, "Ingesting SIL Data")
        progress.start()

        if is_async:
            threading.Thread(
                target=self._run_ingestion_thread,
                args=(settings, progress, override),
                daemon=True
            ).start()
        else:
            self._run_ingestion_thread(settings, progress, override)

    def _run_ingestion_thread(self, settings, progress, override=None):
        session = None
        try:
            session, was_cached = acquire_or_ingest_session(self.view, settings, progress)

            if not session or not session.get("tables"):
                release_session(session)
                sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - No valid tables or rows parsed."), 0)
                return

            msg = "Rapscallion Tools: SIL - Using cached SQLite ingestion." if was_cached else ""
            summary = "" if was_cached else _format_progress_summary(session, progress.elapsed_seconds())
            sublime.set_timeout(lambda: progress.stop(msg, summary=summary), 0)
            self._handle_ready_session(session, settings, override=override)

        except SilIngestionCancelled:
            release_session(session)
            sublime.set_timeout(
                lambda: progress.stop("Rapscallion Tools: SIL - Ingestion cancelled.", cancelled=True),
                0,
            )
        except Exception as e:
            release_session(session)
            err_msg = str(e)
            sublime.set_timeout(lambda: progress.stop(error=True), 0)
            sublime.set_timeout(lambda: sublime.error_message(f"Ingestion Failed:\n{err_msg}"), 0)

    def _handle_ready_session(self, session, settings, override=None):
        parsed_tables = session["tables"]
        ACTIVE_COMPLETIONS["tables"] = list(parsed_tables.keys())
        ACTIVE_COMPLETIONS["column_types"] = _get_session_column_types(session)

        multi_behavior = settings.get("multi_table_behavior", "prompt")
        table_names = list(parsed_tables.keys())

        forced_table = override.get("table_name") if override else None
        if forced_table and forced_table in parsed_tables:
            self._dispatch_query_panel(session, forced_table, parsed_tables[forced_table], override=override)
        elif len(table_names) > 1 and multi_behavior == "prompt":
            sublime.set_timeout(
                lambda: self.view.window().show_quick_panel(
                    table_names,
                    lambda idx: self._on_table_selected(idx, session, parsed_tables, table_names, override=override)
                ),
                0
            )
        else:
            primary_table = table_names[0]
            self._dispatch_query_panel(session, primary_table, parsed_tables[primary_table], override=override)

    def _on_table_selected(self, idx, session, parsed_tables, table_names, override=None):
        if idx == -1:
            release_session(session)
            return
        table_name = table_names[idx]
        self._dispatch_query_panel(session, table_name, parsed_tables[table_name], override=override)

    def _dispatch_query_panel(self, session, table_name, columns, override=None):
        ACTIVE_COMPLETIONS["columns"] = columns
        ACTIVE_COMPLETIONS["table"] = table_name
        ACTIVE_COMPLETIONS["column_types"] = _get_session_column_types(session)

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        override_sql = override.get("initial_query") if override else None
        auto_run = bool(override and override.get("auto_run"))

        if override_sql:
            initial_query = override_sql.strip()
        elif SilSqliteQueryCommand.last_query and SilSqliteQueryCommand.last_table == table_name:
            initial_query = " ".join(SilSqliteQueryCommand.last_query.split())
        else:
            template = settings.get("default_query_template", "SELECT * FROM {table}")
            cols_str = ", ".join(columns) if columns else "*"
            initial_query = (
                template
                .replace("{table}", format_sql_identifier(table_name))
                .replace("{columns}", cols_str)
            )
            initial_query = " ".join(initial_query.split())

        def _do_prompt():
            try:
                self.prompt_query(session, table_name, initial_query, auto_run=auto_run)
            except Exception as e:
                release_session(session)
                print(f"[Rapscallion Tools: SIL] Failed to open query input panel: {e}")

        sublime.set_timeout(_do_prompt, 0)

    def prompt_query(self, session, table_name, query_text, auto_run=False):
        window = self.view.window() or sublime.active_window()
        if not window:
            release_session(session)
            return

        _ensure_query_store_loaded()
        win_id = window.id()
        old_state = QUERY_BAR_STATE.get(win_id)
        if old_state and old_state.get("session") is not None and old_state.get("session") is not session:
            release_session(old_state.get("session"))

        panel = window.create_output_panel(QUERY_BAR_PANEL_NAME)
        if not panel:
            release_session(session)
            return

        panel.set_read_only(False)
        p_settings = panel.settings()
        p_settings.set("is_sil_sql_panel", True)
        p_settings.set("is_sil_query_bar", True)
        p_settings.set("sil_source_view_id", self.view.id())
        p_settings.set("sil_table_name", table_name)
        p_settings.set("auto_complete", True)
        p_settings.set("auto_complete_use_history", False)
        p_settings.set("auto_complete_commit_on_tab", True)
        p_settings.set("auto_complete_selector", "source")
        p_settings.set("word_wrap", False)
        p_settings.set("gutter", False)
        p_settings.set("line_numbers", False)
        p_settings.set("sil_suppress_autocomplete_once", True)

        _assign_sil_sql_syntax(panel)

        panel.run_command("sil_replace_buffer_content", {"content": "\n" + query_text, "cursor_to_end": True})

        QUERY_BAR_STATE[win_id] = {
            "source_view_id": self.view.id(),
            "table_name": table_name,
            "session": session,
            "history_idx": -1,
            "draft_query": query_text,
            "last_status": "",
            "is_error": False,
            "was_truncated": False,
            "running": False,
            "running_conn": None,
        }

        _render_query_bar_toolbar(window, panel, table_name)
        window.run_command("show_panel", {"panel": f"output.{QUERY_BAR_PANEL_NAME}"})
        window.focus_view(panel)

        if auto_run:
            panel.run_command("sil_execute_query_bar")


def _has_query_bar_header(panel):
    """Return True if the query bar buffer has its reserved Line 0 header newline."""
    return bool(panel and panel.size() > 0 and panel.substr(sublime.Region(0, 1)) == "\n")


def _get_query_bar_sql(panel):
    """Return the SQL text from the query bar, excluding the reserved Line 0 header newline."""
    if not panel:
        return ""
    if _has_query_bar_header(panel):
        return panel.substr(sublime.Region(1, panel.size()))
    return panel.substr(sublime.Region(0, panel.size()))


class SilQueryBarSelectAllCommand(sublime_plugin.TextCommand):
    """Selects all SQL text in the query bar while excluding the reserved header line."""

    def is_visible(self):
        return bool(self.view.settings().get("is_sil_query_bar", False))

    def is_enabled(self):
        return bool(self.view.settings().get("is_sil_query_bar", False))

    def run(self, edit):
        start = 1 if _has_query_bar_header(self.view) else 0
        self.view.sel().clear()
        self.view.sel().add(sublime.Region(start, self.view.size()))


class SilQueryBarEnsureHeaderCommand(sublime_plugin.TextCommand):
    """Restores the reserved Line 0 header newline and re-renders the pinned toolbar if removed."""

    def is_visible(self):
        return False

    def is_enabled(self):
        return bool(self.view.settings().get("is_sil_query_bar", False))

    def run(self, edit):
        if self.view.settings().get("sil_healing_header"):
            return
        self.view.settings().set("sil_healing_header", True)
        try:
            if not _has_query_bar_header(self.view):
                self.view.settings().set("sil_suppress_autocomplete_once", True)
                self.view.insert(edit, 0, "\n")

            sel = self.view.sel()
            if sel and any(r.a == 0 or r.b == 0 for r in sel):
                clamped = [sublime.Region(max(1, r.a), max(1, r.b)) for r in sel]
                sel.clear()
                for r in clamped:
                    sel.add(r)

            window = self.view.window() or sublime.active_window()
            if window and window.is_valid():
                st = QUERY_BAR_STATE.get(window.id(), {})
                table_name = st.get("table_name") or self.view.settings().get("sil_table_name", "DATA")
                _render_query_bar_toolbar(
                    window,
                    self.view,
                    table_name,
                    status_text=st.get("last_status", ""),
                    is_error=st.get("is_error", False),
                    was_truncated=st.get("was_truncated", False),
                )
        finally:
            self.view.settings().erase("sil_healing_header")


def _render_query_bar_toolbar(window, panel, table_name, status_text="", is_error=False, is_running=False, was_truncated=None):
    """Renders the compact inline toolbar and live execution feedback pinned at the top of the query bar."""
    if not panel or not panel.is_valid():
        return

    settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    st = QUERY_BAR_STATE.get(window.id(), {}) if window else {}
    is_truncated = bool(st.get("was_truncated", False)) if was_truncated is None else bool(was_truncated)
    reuse_on = bool(settings.get("reuse_results_tab", True))
    reuse_label = "ON" if reuse_on else "OFF"
    fmt_label = str(settings.get("default_result_format", "csv") or "csv").strip().upper()
    if fmt_label == "MARKDOWN":
        fmt_label = "MD"
    max_label = _format_max_rows_label(settings.get("max_result_rows", 50000))
    safe_table = html.escape(str(table_name or "DATA"))

    sep = '<span class="sep">&nbsp;&nbsp;|&nbsp;&nbsp;</span>'

    if is_running:
        controls_html = (
            '<span class="status-warn">⏳ Running...</span>'
            + sep
            + '<a class="btn-close" href="action:cancel_query">⏹ Cancel</a>'
        )
    else:
        status_html = ""
        if status_text:
            if is_error:
                status_cls = "status-err"
            elif is_truncated or "Truncated" in status_text or "cancelled" in status_text:
                status_cls = "status-warn"
            else:
                status_cls = "status-ok"
            status_html = f'<span class="{status_cls}">{html.escape(status_text)}</span>'
            if is_truncated and not is_error:
                status_html += (
                    '&nbsp;&nbsp;<a class="btn-act" href="action:fetch_all">[Fetch All]</a>'
                    '&nbsp;<a class="btn-toggle" href="action:set_max_rows">[Change Max…]</a>'
                )

        controls = [
            '<a class="btn-run" href="action:run">▶ Run</a>',
            '<a class="btn-act" href="action:pick_col">⊞ Cols</a>',
            '<a class="btn-act" href="action:save_query">★ Save</a>',
            f'<a class="btn-toggle" href="action:select_format">Fmt: {html.escape(fmt_label)}</a>',
            f'<a class="btn-toggle" href="action:set_max_rows">Max: {html.escape(max_label)}</a>',
            f'<a class="btn-toggle" href="action:toggle_reuse">↺ Reuse: {reuse_label}</a>',
            '<a class="btn-close" href="action:close">✕ Esc</a>',
            '<span class="hint">↑↓ Hist • Ctrl/Shift+Enter NL</span>',
        ]
        src_id_bar = st.get("source_view_id") or panel.settings().get("sil_source_view_id")
        bar_sess = st.get("session")
        if bar_sess is None and src_id_bar is not None:
            with _CACHE_LOCK:
                bar_sess = SIL_DB_CACHE.get(src_id_bar)
        if bar_sess and bar_sess.get("has_pending_updates"):
            controls.extend([
                '<a class="btn-act" href="action:preview_updates">[Diff]</a>',
                '<a class="btn-run" href="action:apply_updates">[Apply]</a>',
                '<a class="btn-toggle" href="action:export_updated">[Export Copy]</a>',
                '<a class="btn-close" href="action:undo_update">[Undo]</a>',
            ])
        if status_html:
            controls.append(status_html)
        controls_html = sep.join(controls)

    toolbar_html = f"""
    <body id="sil-query-bar-toolbar">
        <style>
            div.bar {{
                padding: 3px 8px;
                background-color: color(var(--background) blend(var(--foreground) 88%));
                border-bottom: 1px solid color(var(--foreground) alpha(0.18));
                font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
                font-size: 11px;
            }}
            span.badge {{
                font-weight: bold;
                color: var(--foreground);
            }}
            span.sep {{
                color: color(var(--foreground) alpha(0.35));
            }}
            a.btn-run {{
                color: var(--bluish);
                text-decoration: none;
                font-weight: bold;
            }}
            a.btn-act {{
                color: var(--cyanish, var(--bluish));
                text-decoration: none;
                font-weight: bold;
            }}
            a.btn-toggle {{
                color: var(--yellowish);
                text-decoration: none;
                font-weight: bold;
            }}
            a.btn-close {{
                color: var(--redish);
                text-decoration: none;
                font-weight: bold;
            }}
            span.hint {{
                color: color(var(--foreground) alpha(0.55));
            }}
            span.status-ok {{
                color: var(--greenish);
                font-weight: bold;
            }}
            span.status-warn {{
                color: var(--yellowish);
                font-weight: bold;
            }}
            span.status-err {{
                color: var(--redish);
                font-weight: bold;
            }}
        </style>
        <div class="bar">
            <span class="badge">SQL [{safe_table}]</span>{sep}{controls_html}
        </div>
    </body>
    """

    def _on_navigate(href):
        try:
            if href == "action:run" and panel.is_valid():
                panel.run_command("sil_execute_query_bar")
            elif href == "action:cancel_query" and panel.is_valid():
                panel.run_command("sil_cancel_query")
            elif href == "action:pick_col" and panel.is_valid():
                panel.run_command("sil_query_bar_pick_column")
            elif href == "action:save_query" and panel.is_valid():
                panel.run_command("sil_save_query")
            elif href == "action:select_format" and panel.is_valid():
                panel.run_command("sil_select_result_format")
            elif href == "action:set_max_rows" and panel.is_valid():
                panel.run_command("sil_set_max_result_rows")
            elif href == "action:fetch_all" and panel.is_valid():
                panel.run_command("sil_execute_query_bar", {"max_rows_override": 0})
            elif href == "action:toggle_reuse" and panel.is_valid():
                panel.run_command("sil_toggle_reuse_results_tab")
                if window and window.is_valid():
                    window.focus_view(panel)
            elif href == "action:preview_updates" and panel.is_valid():
                panel.run_command("sil_preview_updates")
            elif href == "action:apply_updates" and panel.is_valid():
                panel.run_command("sil_apply_updates")
            elif href == "action:export_updated" and panel.is_valid():
                panel.run_command("sil_export_updated_copy")
            elif href == "action:undo_update" and panel.is_valid():
                panel.run_command("sil_undo_last_update")
            elif href == "action:close" and window and window.is_valid():
                window.run_command("hide_panel", {"cancel": True})
        except Exception as nav_err:
            print(f"[RapscallionSILTools] Error in toolbar navigation: {nav_err}")

    p_set = sublime.PhantomSet(panel, "sil_query_bar_toolbar")
    p_set.update([
        sublime.Phantom(sublime.Region(0, 0), toolbar_html, sublime.LAYOUT_INLINE, _on_navigate)
    ])
    QUERY_BAR_PHANTOMS[panel.id()] = p_set


class SilExecuteQueryBarCommand(sublime_plugin.TextCommand):
    """Executes SQL from the persistent Alt+Q query bar without closing it."""

    def is_visible(self):
        return bool(self.view.settings().get("is_sil_query_bar", False))

    def is_enabled(self):
        return bool(self.view.settings().get("is_sil_query_bar", False))

    def run(self, edit, max_rows_override=None):
        panel = self.view
        window = panel.window() or sublime.active_window()
        if not window:
            return

        win_id = window.id()
        source_id = panel.settings().get("sil_source_view_id")
        table_name = panel.settings().get("sil_table_name", "DATA")

        state = QUERY_BAR_STATE.setdefault(win_id, {
            "source_view_id": source_id,
            "table_name": table_name,
            "session": None,
            "history_idx": -1,
            "draft_query": "",
            "last_status": "",
            "is_error": False,
            "was_truncated": False,
            "running": False,
            "running_conn": None,
        })

        query = _get_query_bar_sql(panel).strip()
        if not query:
            err_msg = "Query is empty."
            state["last_status"] = err_msg
            state["is_error"] = True
            state["was_truncated"] = False
            _render_query_bar_toolbar(
                window, panel, table_name, status_text=err_msg, is_error=True, was_truncated=False
            )
            return

        state["history_idx"] = -1
        state["draft_query"] = query

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        if settings.get("confirm_unfiltered_updates", True):
            unfilt = is_unfiltered_dml(query)
            if unfilt:
                ok = sublime.ok_cancel_dialog(
                    f"This {unfilt} statement has no top-level WHERE clause and will modify ALL rows in the table.\n\nProceed?",
                    f"Run {unfilt}",
                )
                if not ok:
                    return

        src_view_chk = _find_view_by_id(source_id)
        cached_chk = state.get("session")
        if cached_chk is None and source_id is not None:
            with _CACHE_LOCK:
                cached_chk = SIL_DB_CACHE.get(source_id)
        if (
            cached_chk
            and cached_chk.get("has_pending_updates")
            and src_view_chk
            and src_view_chk.is_valid()
            and (
                cached_chk.get("change_count") != src_view_chk.change_count()
                or cached_chk.get("disk_sig") != _get_view_disk_sig(src_view_chk)
            )
        ):
            ok_reingest = sublime.ok_cancel_dialog(
                "The source buffer was edited manually while SQL updates are pending in cache.\n\n"
                "Re-ingest from the source buffer and discard pending SQL updates?",
                "Re-ingest & Discard",
            )
            if not ok_reingest:
                return

        progress = SilProgressIndicator(panel, "Executing SQL")
        progress.start()

        threading.Thread(
            target=self._execute_query_worker,
            args=(window, panel, source_id, table_name, query, settings, progress, max_rows_override),
            daemon=True,
        ).start()

    def _execute_query_worker(self, window, panel, source_id, table_name, query, settings, progress, max_rows_override=None):
        win_id = window.id()
        state = QUERY_BAR_STATE.setdefault(win_id, {
            "source_view_id": source_id,
            "table_name": table_name,
            "session": None,
            "history_idx": -1,
            "draft_query": query,
            "last_status": "",
            "is_error": False,
            "was_truncated": False,
            "running": False,
            "running_conn": None,
        })

        try:
            source_view = None
            for w in sublime.windows():
                for v in w.views():
                    if v.id() == source_id:
                        source_view = v
                        break
                if source_view:
                    break

            sess = state.get("session")
            use_existing = False
            if sess and _is_conn_alive(sess.get("conn")):
                if source_view and source_view.is_valid():
                    cc_ok = sess.get("change_count") == source_view.change_count()
                    if settings.get("cache_sqlite_ingestion", True):
                        sig_ok = (
                            sess.get("disk_sig") == _get_view_disk_sig(source_view)
                            and sess.get("settings_sig") == _get_settings_sig(settings)
                        )
                        use_existing = cc_ok and sig_ok
                    else:
                        use_existing = cc_ok
                else:
                    use_existing = True

            if not use_existing:
                if not source_view or not source_view.is_valid():
                    def _on_closed():
                        progress.stop("Rapscallion Tools: SIL - Source SIL/CSV file closed.")
                        state["last_status"] = "Source SIL/CSV file closed."
                        state["is_error"] = True
                        state["was_truncated"] = False
                        _render_query_bar_toolbar(
                            window, panel, table_name,
                            status_text="Source SIL/CSV file closed.",
                            is_error=True,
                            was_truncated=False,
                        )
                    sublime.set_timeout(_on_closed, 0)
                    return

                if sess is not None:
                    release_session(sess)
                sess, _ = acquire_or_ingest_session(source_view, settings, progress)
                if not sess or not sess.get("conn"):
                    release_session(sess)
                    def _on_ingest_fail():
                        progress.stop("Rapscallion Tools: SIL - Re-ingestion failed.")
                        state["last_status"] = "Re-ingestion failed."
                        state["is_error"] = True
                        state["was_truncated"] = False
                        _render_query_bar_toolbar(
                            window, panel, table_name,
                            status_text="Re-ingestion failed.",
                            is_error=True,
                            was_truncated=False,
                        )
                    sublime.set_timeout(_on_ingest_fail, 0)
                    return
                state["session"] = sess

            conn = sess["conn"]
            q_lock = sess.get("query_lock")

            record_query_history(query)
            SilSqliteQueryCommand.last_query = query
            SilSqliteQueryCommand.last_table = table_name

            state["running"] = True
            state["running_conn"] = conn
            sublime.set_timeout(
                lambda: _render_query_bar_toolbar(window, panel, table_name, is_running=True),
                0,
            )

            start_time = time.time()
            try:
                exec_res = execute_sql_with_tracking(
                    sess,
                    query,
                    settings,
                    max_rows_override=max_rows_override,
                )
            finally:
                state["running"] = False
                state["running_conn"] = None

            elapsed = round((time.time() - start_time) * 1000, 1)
            keep_open = bool(settings.get("keep_query_panel_open", True))
            headers = exec_res["headers"]
            rows = exec_res["rows"]
            was_truncated = exec_res["was_truncated"]
            has_rs = exec_res["has_result_set"]
            is_dml = exec_res["is_dml"]
            affected_rows = exec_res["affected_rows"]
            pending_counts = exec_res["pending_counts"]
            verbs = exec_res["verbs"]

            def _on_success():
                progress.stop()
                if not window.is_valid():
                    release_session(sess)
                    return
                if has_rs:
                    export_query_results(
                        window, table_name, headers, rows, elapsed,
                        query=query, source_view_id=source_id, truncated=was_truncated,
                    )
                    trunc_msg = f" (Truncated at {len(rows):,})" if was_truncated else ""
                    dml_msg = f" | Updated {affected_rows:,} row(s)" if is_dml and affected_rows else ""
                    status_text = f"✓ {len(rows):,} row(s) in {elapsed} ms{trunc_msg}{dml_msg}"
                elif is_dml:
                    verb_lbl = _format_dml_action_label(verbs)
                    p_str = format_pending_badge(pending_counts)
                    status_text = f"✓ {verb_lbl} {affected_rows:,} row(s) in {elapsed} ms"
                    if p_str:
                        status_text += f" | Pending: {p_str}"
                else:
                    status_text = f"✓ Completed in {elapsed} ms"

                state["last_status"] = status_text
                state["is_error"] = False
                state["was_truncated"] = bool(was_truncated)
                if source_view and source_view.is_valid():
                    update_cache_status_indicator(source_view, settings)

                apply_mode = str(settings.get("update_apply_mode", "staged") or "staged").strip().lower()
                if is_dml and affected_rows > 0 and source_view and source_view.is_valid():
                    if apply_mode == "auto_apply":
                        source_view.run_command("sil_apply_updates", {"quiet": True})
                        status_text = f"✓ {verb_lbl if not has_rs else 'Updated'} {affected_rows:,} row(s) & applied to source"
                        state["last_status"] = status_text
                    elif apply_mode == "new_tab":
                        source_view.run_command("sil_export_updated_copy")

                if keep_open:
                    _render_query_bar_toolbar(
                        window,
                        panel,
                        table_name,
                        status_text=status_text,
                        is_error=False,
                        was_truncated=was_truncated,
                    )
                    window.run_command("show_panel", {"panel": f"output.{QUERY_BAR_PANEL_NAME}"})
                    if panel.is_valid():
                        window.focus_view(panel)
                else:
                    release_session(sess)
                    state["session"] = None
                    window.run_command("hide_panel", {"cancel": True})

            sublime.set_timeout(_on_success, 0)
        except SilIngestionCancelled:
            def _on_ingest_cancelled():
                progress.stop("Rapscallion Tools: SIL - Ingestion cancelled.", cancelled=True)
                state["last_status"] = "⏹ Ingestion cancelled."
                state["is_error"] = False
                state["was_truncated"] = False
                if window.is_valid():
                    _render_query_bar_toolbar(
                        window, panel, table_name,
                        status_text="⏹ Ingestion cancelled.", is_error=False, was_truncated=False,
                    )
                    window.run_command("show_panel", {"panel": f"output.{QUERY_BAR_PANEL_NAME}"})
                    if panel.is_valid():
                        window.focus_view(panel)
            sublime.set_timeout(_on_ingest_cancelled, 0)
        except sqlite3.OperationalError as oe:
            if "interrupted" in str(oe).lower():
                def _on_cancelled():
                    progress.stop("Rapscallion Tools: SIL - Query cancelled.")
                    state["last_status"] = "⏹ Query cancelled."
                    state["is_error"] = False
                    state["was_truncated"] = False
                    if window.is_valid():
                        _render_query_bar_toolbar(
                            window, panel, table_name,
                            status_text="⏹ Query cancelled.", is_error=False, was_truncated=False,
                        )
                        window.run_command("show_panel", {"panel": f"output.{QUERY_BAR_PANEL_NAME}"})
                        if panel.is_valid():
                            window.focus_view(panel)
                sublime.set_timeout(_on_cancelled, 0)
                return
            err_lines = str(oe).splitlines()
            err_short = (err_lines[0] if err_lines else "SQL Error")[:140]
            err_status = f"⚠ {err_short}"

            def _on_op_error():
                progress.stop()
                state["last_status"] = err_status
                state["is_error"] = True
                state["was_truncated"] = False
                if window.is_valid():
                    _render_query_bar_toolbar(
                        window, panel, table_name, status_text=err_status, is_error=True, was_truncated=False
                    )
                    sublime.status_message(f"Rapscallion Tools: SIL SQL Error - {err_short}")
                    window.run_command("show_panel", {"panel": f"output.{QUERY_BAR_PANEL_NAME}"})
                    if panel.is_valid():
                        window.focus_view(panel)

            sublime.set_timeout(_on_op_error, 0)
        except Exception as e:
            err_lines = str(e).splitlines()
            err_short = (err_lines[0] if err_lines else "SQL Error")[:140]
            err_status = f"⚠ {err_short}"

            def _on_error():
                progress.stop()
                state["last_status"] = err_status
                state["is_error"] = True
                state["was_truncated"] = False
                if window.is_valid():
                    _render_query_bar_toolbar(
                        window, panel, table_name, status_text=err_status, is_error=True, was_truncated=False
                    )
                    sublime.status_message(f"Rapscallion Tools: SIL SQL Error - {err_short}")
                    window.run_command("show_panel", {"panel": f"output.{QUERY_BAR_PANEL_NAME}"})
                    if panel.is_valid():
                        window.focus_view(panel)

            sublime.set_timeout(_on_error, 0)


class SilCancelQueryCommand(sublime_plugin.TextCommand):
    """Cancels an actively executing SQLite query via conn.interrupt()."""

    def is_visible(self):
        return True

    def is_enabled(self):
        window = self.view.window() if self.view else sublime.active_window()
        if not window:
            return False
        st = QUERY_BAR_STATE.get(window.id(), {})
        return bool(st.get("running") and st.get("running_conn"))

    def run(self, edit):
        window = (self.view.window() if self.view else None) or sublime.active_window()
        if not window:
            return
        st = QUERY_BAR_STATE.get(window.id(), {})
        conn = st.get("running_conn")
        if conn is not None:
            try:
                conn.interrupt()
                sublime.status_message("Rapscallion Tools: SIL - Cancelling running query...")
            except Exception as e:
                print(f"[RapscallionSILTools] Failed to interrupt query: {e}")


class SilQueryBarPickColumnCommand(sublime_plugin.TextCommand):
    """Opens a searchable column & type picker for the active Alt+Q query bar and inserts at cursor."""

    def is_visible(self):
        return bool(self.view.settings().get("is_sil_query_bar", False))

    def is_enabled(self):
        return bool(self.view.settings().get("is_sil_query_bar", False))

    def run(self, edit):
        panel = self.view
        window = panel.window() or sublime.active_window()
        if not window:
            return

        source_id = panel.settings().get("sil_source_view_id")
        active_tbl = panel.settings().get("sil_table_name", "DATA")

        session = None
        if source_id is not None:
            with _CACHE_LOCK:
                cand = SIL_DB_CACHE.get(source_id)
                if cand and cand.get("tables"):
                    session = cand
        if not session:
            st = QUERY_BAR_STATE.get(window.id(), {})
            session = st.get("session")

        items = []
        insert_vals = []
        if session and session.get("tables"):
            tables_map = session["tables"]
            col_types = _get_session_column_types(session)
            primary = active_tbl if active_tbl in tables_map else list(tables_map.keys())[0]
            for c in tables_map.get(primary, []):
                ctype = col_types.get(primary, {}).get(c, "TEXT")
                items.append([c, f"{primary} • {ctype}"])
                insert_vals.append(format_sql_identifier(c))
            for other_t, cols in tables_map.items():
                if other_t == primary:
                    continue
                for c in cols:
                    ctype = col_types.get(other_t, {}).get(c, "TEXT")
                    items.append([f"{other_t}.{c}", f"{other_t} • {ctype}"])
                    insert_vals.append(f"{format_sql_identifier(other_t)}.{format_sql_identifier(c)}")
        else:
            for c in ACTIVE_COMPLETIONS.get("columns", []):
                items.append([c, f"{active_tbl} • Column"])
                insert_vals.append(format_sql_identifier(c))

        if not items:
            sublime.status_message("Rapscallion Tools: SIL - No schema columns available.")
            return

        def _on_pick(idx):
            if idx != -1 and panel.is_valid():
                panel.run_command("insert", {"characters": insert_vals[idx]})
            if window.is_valid() and panel.is_valid():
                window.focus_view(panel)

        window.show_quick_panel(items, _on_pick, flags=sublime.MONOSPACE_FONT)


class SilQueryBarHistoryCommand(sublime_plugin.TextCommand):
    """Cycles through QUERY_HISTORY in the Alt+Q query bar on Up/Down."""

    def is_visible(self):
        return bool(self.view.settings().get("is_sil_query_bar", False))

    def is_enabled(self):
        return bool(self.view.settings().get("is_sil_query_bar", False))

    def run(self, edit, direction="prev"):
        sel = self.view.sel()
        if not sel:
            return

        has_hdr = _has_query_bar_header(self.view)
        first_sql_row = 1 if has_hdr else 0
        cur_row, _ = self.view.rowcol(sel[0].b)
        last_row, _ = self.view.rowcol(self.view.size())
        if direction == "prev" and cur_row > first_sql_row:
            self.view.run_command("move", {"by": "lines", "forward": False})
            return
        if direction == "next" and cur_row < last_row:
            self.view.run_command("move", {"by": "lines", "forward": True})
            return

        if not QUERY_HISTORY:
            return

        window = self.view.window() or sublime.active_window()
        if not window:
            return
        win_id = window.id()
        state = QUERY_BAR_STATE.setdefault(win_id, {
            "source_view_id": self.view.settings().get("sil_source_view_id"),
            "table_name": self.view.settings().get("sil_table_name", "DATA"),
            "session": None,
            "history_idx": -1,
            "draft_query": "",
            "last_status": "",
            "is_error": False,
        })

        idx = state.get("history_idx", -1)
        current_text = _get_query_bar_sql(self.view)

        if direction == "prev":
            if idx == -1:
                state["draft_query"] = current_text
                new_idx = 1 if (current_text.strip() == QUERY_HISTORY[0] and len(QUERY_HISTORY) > 1) else 0
            elif idx + 1 < len(QUERY_HISTORY):
                new_idx = idx + 1
            else:
                return
            new_text = QUERY_HISTORY[new_idx]
        else:
            if idx == -1:
                return
            if idx > 0:
                new_idx = idx - 1
                new_text = QUERY_HISTORY[new_idx]
            else:
                new_idx = -1
                new_text = state.get("draft_query", "")

        state["history_idx"] = new_idx
        self.view.settings().set("sil_suppress_autocomplete_once", True)
        if has_hdr:
            self.view.replace(edit, sublime.Region(1, self.view.size()), new_text)
        else:
            self.view.replace(edit, sublime.Region(0, self.view.size()), "\n" + new_text)
        end_pt = self.view.size()
        self.view.sel().clear()
        self.view.sel().add(sublime.Region(end_pt, end_pt))
        self.view.show(end_pt)


# ==============================================================================
# Feature: 1-Click Column Value Frequency Analysis (Alt + F)
# ==============================================================================

class SilColumnFrequencyCommand(sublime_plugin.TextCommand):
    """Generates a value frequency distribution report on the current column."""

    def is_visible(self):
        return is_sil_or_csv_view(self.view)

    def is_enabled(self):
        return is_sil_or_csv_view(self.view) and self.view.size() > 0

    def run(self, edit, column_name=None):
        view = self.view
        window = view.window() or sublime.active_window()
        if not window:
            return

        sel = view.sel()
        pt = sel[0].b if sel else 0

        target_col = column_name
        tab_name = view.name() or ""
        file_name = view.file_name() or ""

        if not target_col and parse_row_at_point:
            col_idx, field_name, _ = parse_row_at_point(view, pt)
            if field_name and not field_name.startswith("Col "):
                target_col = field_name

        if not target_col and parse_csv_column_at_point:
            if "Results." in tab_name or file_name.lower().endswith((".csv", ".tsv")):
                c_idx, c_name = parse_csv_column_at_point(view, pt)
                if c_name and not c_name.startswith("Col "):
                    target_col = c_name

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        progress = SilProgressIndicator(view, "Analyzing Column Frequency")
        progress.start()

        def _do_analyze():
            session = None
            try:
                session, _ = acquire_or_ingest_session(view, settings, progress)
                if not session or not session.get("tables"):
                    release_session(session)
                    sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - No valid data to analyze."), 0)
                    return

                parsed_tables = session["tables"]
                table_name = list(parsed_tables.keys())[0]
                available_cols = parsed_tables[table_name]

                summary = _format_progress_summary(session, progress.elapsed_seconds())
                sublime.set_timeout(lambda: progress.stop(summary=summary), 0)

                if target_col and target_col.upper() in [c.upper() for c in available_cols]:
                    matched = [c for c in available_cols if c.upper() == target_col.upper()][0]
                    self._execute_frequency(session, table_name, matched)
                else:
                    def _on_col_selected(idx):
                        if idx == -1:
                            release_session(session)
                            return
                        chosen = available_cols[idx]
                        threading.Thread(
                            target=self._execute_frequency,
                            args=(session, table_name, chosen),
                            daemon=True
                        ).start()

                    sublime.set_timeout(
                        lambda: window.show_quick_panel(
                            available_cols,
                            _on_col_selected,
                            flags=sublime.MONOSPACE_FONT
                        ),
                        0
                    )
            except SilIngestionCancelled:
                release_session(session)
                sublime.set_timeout(
                    lambda: progress.stop("Rapscallion Tools: SIL - Ingestion cancelled.", cancelled=True),
                    0,
                )
            except Exception as e:
                release_session(session)
                err_msg = str(e)
                sublime.set_timeout(lambda: progress.stop(error=True), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"Frequency Analysis Failed:\n{err_msg}"), 0)

        threading.Thread(target=_do_analyze, daemon=True).start()

    def _execute_frequency(self, session, table_name, column_name):
        conn = session.get("conn") if session else None
        q_lock = session.get("query_lock") if session else None
        try:
            freq_query = (
                f'SELECT COALESCE("{column_name}", \'(NULL)\') AS "{column_name}", '
                f'COUNT(*) AS "Count", '
                f'ROUND(COUNT(*) * 100.0 / (SELECT COUNT(*) FROM "{table_name}"), 2) AS "Percentage %" '
                f'FROM "{table_name}" '
                f'GROUP BY "{column_name}" '
                f'ORDER BY "Count" DESC;'
            )
            start_time = time.time()
            settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
            if q_lock:
                with q_lock:
                    cursor = conn.cursor()
                    cursor.execute(freq_query)
                    rows, was_truncated = _fetch_rows_bounded(cursor, settings)
                    headers = [desc[0] for desc in cursor.description]
            else:
                cursor = conn.cursor()
                cursor.execute(freq_query)
                rows, was_truncated = _fetch_rows_bounded(cursor, settings)
                headers = [desc[0] for desc in cursor.description]

            release_session(session)
            elapsed = round((time.time() - start_time) * 1000, 1)

            window = self.view.window() or sublime.active_window()
            if not window:
                return

            sublime.set_timeout(
                lambda: export_query_results(
                    window,
                    table_name,
                    headers,
                    rows,
                    elapsed,
                    query_name=f"{column_name} Frequency",
                    query=freq_query,
                    source_view_id=self.view.id(),
                    truncated=was_truncated,
                ),
                0
            )
        except Exception as e:
            release_session(session)
            sublime.set_timeout(lambda: sublime.error_message(f"Query Error:\n{e}"), 0)


# ==============================================================================
# Feature: "Goto Column N" & Schema Inspector (Alt + G)
# ==============================================================================

class SilGotoColumnCommand(sublime_plugin.TextCommand):
    """Displays table schema & column jump navigator directly in the editor."""

    def is_visible(self):
        return is_sil_or_csv_view(self.view)

    def is_enabled(self):
        return is_sil_or_csv_view(self.view) and self.view.size() > 0

    def run(self, edit):
        view = self.view
        window = view.window() or sublime.active_window()
        if not window:
            return

        sel = view.sel()
        pt = sel[0].b if sel else 0

        # 1. Retrieve headers for view
        headers = None
        if get_header_fields:
            headers = get_header_fields(view, pt)

        csv_delim = detect_csv_delimiter(view) if detect_csv_delimiter else ","
        csv_header_reg = None
        if not headers:
            # Check if CSV / TSV (skip leading # / -- comment lines)
            pt_scan = 0
            max_scan = min(view.size(), 16384)
            while pt_scan < max_scan:
                l_reg = view.line(pt_scan)
                l_txt = view.substr(l_reg)
                s_txt = l_txt.strip()
                if s_txt and not s_txt.startswith("#") and not s_txt.startswith("--"):
                    try:
                        reader = csv.reader([l_txt], delimiter=csv_delim)
                        row = next(reader, None)
                        if row and len(row) > 1:
                            headers = [c.strip() for c in row if c.strip()]
                            csv_header_reg = l_reg
                    except Exception:
                        pass
                    break
                pt_scan = l_reg.end() + 1

        if not headers:
            # Fallback search for first SELECT ... FROM
            first_header = view.find(r'(?is)SELECT\s+([^;]+?)\s+FROM\b', 0)
            if first_header:
                txt = view.substr(first_header)
                m = re.search(r'(?is)SELECT\s+(.*?)\s+FROM\b', txt)
                if m:
                    headers = [re.sub(r'["\'\[\]\s]', '', f) for f in m.group(1).split(',') if f.strip()]

        if not headers:
            sublime.status_message("Rapscallion Tools: SIL - No table schema or headers found.")
            return

        # 2. Inspect sample tokens from current line (or first data row)
        cur_line = view.line(pt)
        cur_line_text = view.substr(cur_line)
        cur_stripped = cur_line_text.strip()
        is_comment_line = cur_stripped.startswith("#") or cur_stripped.startswith("--")
        spans = [] if is_comment_line else extract_row_tokens(cur_line_text, delimiter=csv_delim)

        target_line = cur_line
        if not spans or (not cur_line_text.lstrip().startswith('(') and len(spans) <= 1) or (csv_header_reg and cur_line.begin() == csv_header_reg.begin()):
            # Locate first data row in buffer
            first_data = view.find(r'^\s*\(', 0)
            if first_data:
                target_line = view.line(first_data.begin())
                spans = extract_row_tokens(view.substr(target_line), delimiter=csv_delim)
            elif csv_header_reg and csv_header_reg.end() < view.size():
                # First non-comment row after CSV header
                pt_data = csv_header_reg.end() + 1
                while pt_data < view.size():
                    d_reg = view.line(pt_data)
                    d_txt = view.substr(d_reg).strip()
                    if d_txt and not d_txt.startswith("#") and not d_txt.startswith("--"):
                        target_line = d_reg
                        spans = extract_row_tokens(view.substr(target_line), delimiter=csv_delim)
                        break
                    pt_data = d_reg.end() + 1
            elif view.line(0).end() < view.size():
                target_line = view.line(view.text_point(1, 0))
                spans = extract_row_tokens(view.substr(target_line), delimiter=csv_delim)

        # 3. Build quick panel list
        items = []
        for i, h in enumerate(headers):
            val = spans[i][2] if spans and i < len(spans) else ""
            if len(val) > 50:
                val = val[:47] + "..."
            sample_str = f"Value: {val}" if val else "(empty)"
            items.append([f"Col {i + 1}: {h}", sample_str])

        def _on_col_selected(idx):
            if idx == -1:
                return

            col_name = headers[idx]
            line_str = view.substr(target_line)
            line_spans = extract_row_tokens(line_str, delimiter=csv_delim)

            if line_spans and idx < len(line_spans):
                start_offset, end_offset, tok_text = line_spans[idx]
                col_start = target_line.begin() + start_offset
                col_end = target_line.begin() + end_offset

                settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
                select_inner = settings.get("goto_column_select_inner_value", False)
                if select_inner and len(tok_text) >= 2 and (
                    (tok_text.startswith("'") and tok_text.endswith("'")) or
                    (tok_text.startswith('"') and tok_text.endswith('"'))
                ):
                    sel_region = sublime.Region(col_start + 1, col_end - 1)
                else:
                    sel_region = sublime.Region(col_start, col_end)

                view.sel().clear()
                view.sel().add(sel_region)
                view.show_at_center(sel_region)
                sublime.status_message(f"Rapscallion Tools: SIL - Selected Col {idx + 1}: {col_name}")

                if settings.get("goto_column_show_popup", True) and show_field_popup:
                    sublime.set_timeout(
                        lambda: show_field_popup(view, col_start, idx, col_name, tok_text),
                        80
                    )
            else:
                view.sel().clear()
                view.sel().add(target_line.begin())
                view.show_at_center(target_line.begin())
                sublime.status_message(f"Rapscallion Tools: SIL - Selected Col {idx + 1}: {col_name}")

        window.show_quick_panel(items, _on_col_selected, flags=sublime.MONOSPACE_FONT)


# ==============================================================================
# Feature: Multi-Line SQL Query Scratchpad Tab (Ctrl + Alt + Q)
# ==============================================================================

class SilOpenScratchpadCommand(sublime_plugin.TextCommand):
    """Opens a dedicated multi-line SQL scratchpad tab for querying the active SIL/CSV view."""

    def is_visible(self):
        return is_sil_or_csv_view(self.view) or self.view.settings().get("is_sil_scratchpad", False)

    def is_enabled(self):
        return is_sil_or_csv_view(self.view) and self.view.size() > 0

    def run(self, edit):
        view = self.view
        window = view.window() or sublime.active_window()
        if not window:
            return

        source_id = view.id()
        current_cc = view.change_count()
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")

        # Fast-path: extract headers from the head of the buffer (< 50 ms even on 90 MB files)
        fast_headers = extract_headers_fast(view)
        cached_session = get_cached_session(view, settings)

        if cached_session is not None:
            tables = cached_session.get("tables") or fast_headers
            if tables:
                self._open_scratchpad_view(window, source_id, tables)
                sublime.status_message("Rapscallion Tools: SIL - Reusing cached SQLite session.")
                return

        if fast_headers:
            # Open the scratchpad immediately and pre-warm SQLite in the background
            self._open_scratchpad_view(window, source_id, fast_headers)

            progress = SilProgressIndicator(view, "Indexing SIL Data in Background")
            progress.start()

            def _prewarm():
                try:
                    session, _ = acquire_or_ingest_session(view, settings, progress)
                    if not session or not session.get("tables"):
                        sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - No valid data found."), 0)
                        return
                    parsed_tables = session["tables"]
                    ACTIVE_COMPLETIONS["columns"] = parsed_tables[session["table_name"]]
                    ACTIVE_COMPLETIONS["table"] = session["table_name"]
                    ACTIVE_COMPLETIONS["tables"] = list(parsed_tables.keys())
                    summary = _format_progress_summary(session, progress.elapsed_seconds())
                    sublime.set_timeout(
                        lambda: progress.stop("Rapscallion Tools: SIL - SQLite ready for Ctrl+Enter.", summary=summary),
                        0,
                    )
                except SilIngestionCancelled:
                    sublime.set_timeout(
                        lambda: progress.stop("Rapscallion Tools: SIL - Ingestion cancelled.", cancelled=True),
                        0,
                    )
                except Exception as e:
                    err_msg = str(e)
                    sublime.set_timeout(lambda: progress.stop(error=True), 0)
                    sublime.set_timeout(lambda: sublime.status_message(f"Rapscallion Tools: SIL - Background ingestion error: {err_msg}"), 0)

            threading.Thread(target=_prewarm, daemon=True).start()
            return

        # Fallback if fast header scan didn't find headers
        progress = SilProgressIndicator(view, "Preparing SQL Scratchpad")
        progress.start()

        def _do_open():
            try:
                session, _ = acquire_or_ingest_session(view, settings, progress)
                if not session or not session.get("tables"):
                    sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - No valid data found."), 0)
                    return

                parsed_tables = session["tables"]
                summary = _format_progress_summary(session, progress.elapsed_seconds())
                sublime.set_timeout(lambda: progress.stop(summary=summary), 0)
                sublime.set_timeout(lambda: self._open_scratchpad_view(window, source_id, parsed_tables), 0)
            except SilIngestionCancelled:
                sublime.set_timeout(
                    lambda: progress.stop("Rapscallion Tools: SIL - Ingestion cancelled.", cancelled=True),
                    0,
                )
            except Exception as e:
                err_msg = str(e)
                sublime.set_timeout(lambda: progress.stop(error=True), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"Scratchpad Error:\n{err_msg}"), 0)

        threading.Thread(target=_do_open, daemon=True).start()

    def _open_scratchpad_view(self, window, source_id, parsed_tables):
        table_name = list(parsed_tables.keys())[0]
        columns = parsed_tables[table_name]

        ACTIVE_COMPLETIONS["columns"] = columns
        ACTIVE_COMPLETIONS["table"] = table_name
        ACTIVE_COMPLETIONS["tables"] = list(parsed_tables.keys())

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        mode = str(settings.get("scratchpad_mode", "panel")).lower()

        cols_comment = ", ".join(columns[:15]) + ("..." if len(columns) > 15 else "")
        default_sp_tmpl = settings.get("scratchpad_default_query_template", "SELECT *\nFROM {table}\nLIMIT 100;")
        cols_str = ", ".join(columns) if columns else "*"
        default_sql = (
            default_sp_tmpl
            .replace("{table}", format_sql_identifier(table_name))
            .replace("{columns}", cols_str)
        )
        if not default_sql.endswith("\n"):
            default_sql += "\n"

        if mode == "panel":
            initial_sql = (
                f"\n"
                f"-- Table: {table_name} ({len(columns)} columns)\n"
                f"-- Columns: {cols_comment}\n\n"
                f"{default_sql}"
            )
        else:
            initial_sql = (
                f"-- Rapscallion SIL SQL Scratchpad\n"
                f"-- Press Ctrl+Enter to execute query (or selected SQL)\n"
                f"-- Table: {table_name} ({len(columns)} columns)\n"
                f"-- Columns: {cols_comment}\n\n"
                f"{default_sql}"
            )

        if mode == "panel":
            panel = window.find_output_panel(SCRATCHPAD_PANEL_NAME)
            is_same_source = (
                panel is not None
                and panel.settings().get("sil_source_view_id") == source_id
                and panel.size() > 0
            )
            if not is_same_source:
                panel = window.create_output_panel(SCRATCHPAD_PANEL_NAME)
                panel.set_read_only(False)
                panel.settings().set("is_sil_scratchpad", True)
                panel.settings().set("sil_source_view_id", source_id)
                panel.settings().set("sil_table_name", table_name)
                panel.settings().set("auto_complete", True)
                panel.settings().set("auto_complete_commit_on_tab", True)
                panel.settings().set("gutter", True)
                panel.settings().set("line_numbers", True)
                _assign_sil_sql_syntax(panel)
                panel.run_command("append", {"characters": initial_sql})
                self._attach_panel_toolbar(window, panel, table_name)

            window.run_command("show_panel", {"panel": f"output.{SCRATCHPAD_PANEL_NAME}"})
            window.focus_view(panel)
            sublime.status_message(f"Rapscallion Tools: SIL - Scratchpad panel ready for '{table_name}'. Press Ctrl+Enter to run, Esc to close.")
            return

        if mode == "split":
            if window.num_groups() == 1:
                ratio = float(settings.get("scratchpad_split_ratio", 0.35))
                ratio = max(0.15, min(0.70, ratio))
                window.settings().set("sil_scratchpad_saved_layout", window.layout())
                window.set_layout({
                    "cols": [0.0, 1.0],
                    "rows": [0.0, round(1.0 - ratio, 4), 1.0],
                    "cells": [[0, 0, 1, 1], [0, 1, 1, 2]],
                })
            window.focus_group(min(1, window.num_groups() - 1))

        scratch = window.new_file()
        scratch.set_name(f"[{table_name} Query.sql]")
        scratch.set_scratch(True)

        s_settings = scratch.settings()
        s_settings.set("is_sil_scratchpad", True)
        if mode == "split":
            s_settings.set("is_sil_split_scratchpad", True)
        s_settings.set("sil_source_view_id", source_id)
        s_settings.set("sil_table_name", table_name)
        s_settings.set("auto_complete", True)
        s_settings.set("auto_complete_commit_on_tab", True)

        _assign_sil_sql_syntax(scratch)

        scratch.run_command("append", {"characters": initial_sql})
        sublime.status_message(f"Rapscallion Tools: SIL - Opened scratchpad for '{table_name}'. Press Ctrl+Enter to run.")

    def _attach_panel_toolbar(self, window, panel, table_name):
        import html as _html
        safe_table = _html.escape(table_name)
        toolbar_html = f"""
        <body id="sil-scratchpad-bar">
            <style>
                div.bar {{
                    padding: 3px 8px;
                    background-color: color-mix(in srgb, var(--background) 88%, var(--foreground));
                    border-bottom: 1px solid color-mix(in srgb, var(--foreground) 18%, transparent);
                    font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
                    font-size: 11px;
                }}
                span.title {{
                    font-weight: bold;
                    color: var(--foreground);
                    margin-right: 12px;
                }}
                a.btn-run {{
                    color: var(--bluish);
                    text-decoration: none;
                    font-weight: bold;
                    margin-right: 10px;
                }}
                a.btn-close {{
                    color: var(--redish);
                    text-decoration: none;
                    font-weight: bold;
                }}
            </style>
            <div class="bar">
                <span class="title">SIL SQL Scratchpad ({safe_table})</span>
                <a class="btn-run" href="action:run">▶ Run (Ctrl+Enter)</a>
                <a class="btn-close" href="action:close">✕ Close (Esc)</a>
            </div>
        </body>
        """

        def _on_navigate(href):
            if href == "action:run" and panel.is_valid():
                panel.run_command("sil_execute_scratchpad")
            elif href == "action:close" and window.is_valid():
                window.run_command("hide_panel", {"cancel": True})

        p_set = sublime.PhantomSet(panel, "sil_scratchpad_toolbar")
        p_set.update([
            sublime.Phantom(sublime.Region(0, 0), toolbar_html, sublime.LAYOUT_INLINE, _on_navigate)
        ])
        SCRATCHPAD_PHANTOMS[panel.id()] = p_set


class SilExecuteScratchpadCommand(sublime_plugin.TextCommand):
    """Executes SQL in the active scratchpad buffer and outputs results."""

    def is_visible(self):
        return self.view.settings().get("is_sil_scratchpad", False)

    def is_enabled(self):
        return self.view.settings().get("is_sil_scratchpad", False)

    def run(self, edit, max_rows_override=None):
        view = self.view
        window = view.window() or sublime.active_window()
        if not window:
            return

        source_id = view.settings().get("sil_source_view_id")
        table_name = view.settings().get("sil_table_name", "DATA")

        sel = view.sel()
        selected_text = ""
        if sel and not sel[0].empty():
            selected_text = view.substr(sel[0]).strip()

        if selected_text:
            query = selected_text
        else:
            query = view.substr(sublime.Region(0, view.size())).strip()

        clean_lines = []
        for line in query.splitlines():
            stripped = line.strip()
            if not stripped.startswith("--"):
                clean_lines.append(line)
        query = "\n".join(clean_lines).strip()

        if not query:
            sublime.status_message("Rapscallion Tools: SIL - Scratchpad query is empty.")
            return

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        if settings.get("confirm_unfiltered_updates", True):
            unfilt = is_unfiltered_dml(query)
            if unfilt:
                ok = sublime.ok_cancel_dialog(
                    f"This {unfilt} statement has no top-level WHERE clause and will modify ALL rows in the table.\n\nProceed?",
                    f"Run {unfilt}",
                )
                if not ok:
                    return

        src_view_chk = _find_view_by_id(source_id)
        session = SCRATCHPAD_SESSIONS.get(source_id)
        if (
            session
            and session.get("has_pending_updates")
            and src_view_chk
            and src_view_chk.is_valid()
            and (
                session.get("change_count") != src_view_chk.change_count()
                or session.get("disk_sig") != _get_view_disk_sig(src_view_chk)
            )
        ):
            ok_reingest = sublime.ok_cancel_dialog(
                "The source buffer was edited manually while SQL updates are pending in cache.\n\n"
                "Re-ingest from the source buffer and discard pending SQL updates?",
                "Re-ingest & Discard",
            )
            if not ok_reingest:
                return

        progress = SilProgressIndicator(view, "Executing SQL")
        progress.start()

        def _do_execute():
            cur_session = None
            try:
                source_view = None
                for w in sublime.windows():
                    for v in w.views():
                        if v.id() == source_id:
                            source_view = v
                            break
                    if source_view:
                        break

                if not source_view or not source_view.is_valid():
                    sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - Source SIL/CSV file closed."), 0)
                    return

                cur_session, _ = acquire_or_ingest_session(source_view, settings, progress)
                if not cur_session or not cur_session.get("conn"):
                    release_session(cur_session)
                    sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - Re-ingestion failed."), 0)
                    return

                record_query_history(query)
                SilSqliteQueryCommand.last_query = query
                SilSqliteQueryCommand.last_table = table_name

                start_time = time.time()
                exec_res = execute_sql_with_tracking(
                    cur_session,
                    query,
                    settings,
                    max_rows_override=max_rows_override,
                )

                release_session(cur_session)
                elapsed = round((time.time() - start_time) * 1000, 1)
                headers = exec_res["headers"]
                rows = exec_res["rows"]
                was_truncated = exec_res["was_truncated"]
                has_rs = exec_res["has_result_set"]
                is_dml = exec_res["is_dml"]
                affected_rows = exec_res["affected_rows"]
                pending_counts = exec_res["pending_counts"]
                verbs = exec_res["verbs"]

                def _finish_scratch():
                    progress.stop()
                    if has_rs:
                        export_query_results(
                            window, table_name, headers, rows, elapsed,
                            query=query, source_view_id=source_id, truncated=was_truncated,
                        )
                    elif is_dml:
                        verb_lbl = _format_dml_action_label(verbs)
                        p_str = format_pending_badge(pending_counts)
                        msg = f"Rapscallion Tools: SIL - {verb_lbl} {affected_rows:,} row(s) in {elapsed} ms"
                        if p_str:
                            msg += f" | Pending: {p_str} (Apply via Ctrl+Alt+I, W)"
                        sublime.status_message(msg)

                    if source_view and source_view.is_valid():
                        update_cache_status_indicator(source_view, settings)

                    apply_mode = str(settings.get("update_apply_mode", "staged") or "staged").strip().lower()
                    if is_dml and affected_rows > 0 and source_view and source_view.is_valid():
                        if apply_mode == "auto_apply":
                            source_view.run_command("sil_apply_updates", {"quiet": True})
                        elif apply_mode == "new_tab":
                            source_view.run_command("sil_export_updated_copy")

                    _refresh_active_query_bar_toolbar(source_view)

                sublime.set_timeout(_finish_scratch, 0)
            except SilIngestionCancelled:
                release_session(cur_session)
                sublime.set_timeout(
                    lambda: progress.stop("Rapscallion Tools: SIL - Ingestion cancelled.", cancelled=True),
                    0,
                )
            except Exception as e:
                release_session(cur_session)
                err_msg = str(e)
                sublime.set_timeout(lambda: progress.stop(error=True), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"SQL Execution Error:\n{err_msg}"), 0)

        threading.Thread(target=_do_execute, daemon=True).start()


# ==============================================================================
# Feature: Query History & Analytical Presets
# ==============================================================================

class SilQueryPresetsCommand(sublime_plugin.TextCommand):
    """Executes preset analytical queries or recalls query history."""

    def is_visible(self):
        return is_sil_or_csv_view(self.view)

    def is_enabled(self):
        return is_sil_or_csv_view(self.view) and self.view.size() > 0

    def run(self, edit):
        view = self.view
        window = view.window() or sublime.active_window()
        if not window:
            return

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        progress = SilProgressIndicator(view, "Preparing Ingestion")
        progress.start()

        def _do_prepare():
            session = None
            try:
                session, _ = acquire_or_ingest_session(view, settings, progress)
                if not session or not session.get("tables"):
                    release_session(session)
                    sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - No valid data found."), 0)
                    return

                _ensure_query_store_loaded()
                parsed_tables = session["tables"]
                table_name = list(parsed_tables.keys())[0]
                available_cols = parsed_tables[table_name]
                summary = _format_progress_summary(session, progress.elapsed_seconds())
                sublime.set_timeout(lambda: progress.stop(summary=summary), 0)

                saved_snapshot = list(SAVED_QUERIES)
                hist_snapshot = list(QUERY_HISTORY)
                items = []
                for entry in saved_snapshot:
                    resolved_sql = entry["sql"].replace("{table}", format_sql_identifier(table_name))
                    items.append([f"★ Saved: {entry['name']}", resolved_sql])

                for label, sql_tmpl in PRESET_QUERIES:
                    items.append([f"Preset: {label}", sql_tmpl.replace('{table}', table_name)])

                for q in hist_snapshot:
                    items.append(["Recent Query", q])

                saved_count = len(saved_snapshot)
                preset_count = len(PRESET_QUERIES)

                def _on_select(idx):
                    if idx == -1:
                        release_session(session)
                        return

                    if idx < saved_count:
                        sql = saved_snapshot[idx]["sql"].replace("{table}", format_sql_identifier(table_name))
                        threading.Thread(
                            target=self._run_query_thread,
                            args=(session, table_name, sql),
                            daemon=True
                        ).start()
                    elif idx < saved_count + preset_count:
                        label, tmpl = PRESET_QUERIES[idx - saved_count]
                        if "{col}" in tmpl:
                            def _on_col_pick(c_idx):
                                if c_idx == -1:
                                    release_session(session)
                                    return
                                chosen_col = available_cols[c_idx]
                                sql = tmpl.replace("{table}", table_name).replace("{col}", chosen_col)
                                threading.Thread(
                                    target=self._run_query_thread,
                                    args=(session, table_name, sql),
                                    daemon=True
                                ).start()

                            sublime.set_timeout(
                                lambda: window.show_quick_panel(
                                    available_cols,
                                    _on_col_pick,
                                    flags=sublime.MONOSPACE_FONT
                                ),
                                0
                            )
                        else:
                            sql = tmpl.replace("{table}", table_name)
                            threading.Thread(
                                target=self._run_query_thread,
                                args=(session, table_name, sql),
                                daemon=True
                            ).start()
                    else:
                        history_idx = idx - saved_count - preset_count
                        sql = hist_snapshot[history_idx]
                        threading.Thread(
                            target=self._run_query_thread,
                            args=(session, table_name, sql),
                            daemon=True
                        ).start()

                sublime.set_timeout(
                    lambda: window.show_quick_panel(
                        items,
                        _on_select
                    ),
                    0
                )
            except SilIngestionCancelled:
                release_session(session)
                sublime.set_timeout(
                    lambda: progress.stop("Rapscallion Tools: SIL - Ingestion cancelled.", cancelled=True),
                    0,
                )
            except Exception as e:
                release_session(session)
                err_msg = str(e)
                sublime.set_timeout(lambda: progress.stop(error=True), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"Presets Error:\n{err_msg}"), 0)

        threading.Thread(target=_do_prepare, daemon=True).start()

    def _run_query_thread(self, session, table_name, sql):
        record_query_history(sql)
        SilSqliteQueryCommand.last_query = sql
        SilSqliteQueryCommand.last_table = table_name

        conn = session.get("conn") if session else None
        q_lock = session.get("query_lock") if session else None
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        start_time = time.time()
        try:
            headers, rows, was_truncated = _execute_bounded_query(
                conn, q_lock, sql, settings, commit_mutating=False
            )
            release_session(session)
            elapsed = round((time.time() - start_time) * 1000, 1)

            window = self.view.window() or sublime.active_window()
            if window:
                sublime.set_timeout(
                    lambda: export_query_results(
                        window, table_name, headers, rows, elapsed,
                        query=sql, source_view_id=self.view.id(), truncated=was_truncated,
                    ),
                    0
                )
        except Exception as e:
            err_msg = str(e)
            release_session(session)
            sublime.set_timeout(lambda: sublime.error_message(f"Query Execution Error:\n{err_msg}"), 0)


class SilScratchpadLifecycleListener(sublime_plugin.EventListener):
    def on_text_command(self, view, command_name, args):
        try:
            if not view or not view.settings().get("is_sil_query_bar"):
                return None
            if command_name == "select_all":
                return ("sil_query_bar_select_all", None)
            if command_name == "left_delete" or (command_name == "delete_word" and args and not args.get("forward", True)):
                sel = view.sel()
                if sel and _has_query_bar_header(view) and all(r.empty() and r.a <= 1 for r in sel):
                    return ("noop", None)
            return None
        except Exception as e:
            print(f"[RapscallionSILTools] Error in on_text_command: {e}")
            return None

    def on_selection_modified(self, view):
        try:
            if view and view.is_valid() and view.settings().get("is_sil_query_bar") and _has_query_bar_header(view):
                sel = view.sel()
                if sel and any(r.a == 0 or r.b == 0 for r in sel):
                    clamped = [sublime.Region(max(1, r.a), max(1, r.b)) for r in sel]
                    sel.clear()
                    for r in clamped:
                        sel.add(r)
        except Exception as e:
            print(f"[RapscallionSILTools] Error in on_selection_modified: {e}")

    def on_modified(self, view):
        try:
            if (
                view
                and view.is_valid()
                and view.settings().get("is_sil_query_bar")
                and not view.settings().get("sil_healing_header")
            ):
                if not _has_query_bar_header(view):
                    view.run_command("sil_query_bar_ensure_header")
        except Exception as e:
            print(f"[RapscallionSILTools] Error in on_modified: {e}")

    def on_pre_close(self, view):
        try:
            if view.settings().get("is_sil_split_scratchpad"):
                window = view.window()
                if window and window.settings().has("sil_scratchpad_saved_layout"):
                    sublime.set_timeout(lambda: self._check_collapse_split(window), 50)
        except Exception as e:
            print(f"[RapscallionSILTools] Error in on_pre_close: {e}")

    def _check_collapse_split(self, window):
        try:
            if not window or not window.is_valid():
                return
            if not window.settings().has("sil_scratchpad_saved_layout"):
                return
            has_split_scratchpad = any(
                v.settings().get("is_sil_split_scratchpad", False)
                for v in window.views()
            )
            if not has_split_scratchpad and window.num_groups() > 1:
                # Only collapse if the secondary group is empty
                if len(window.views_in_group(1)) == 0:
                    saved = window.settings().get("sil_scratchpad_saved_layout")
                    window.settings().erase("sil_scratchpad_saved_layout")
                    if saved and isinstance(saved, dict) and "cols" in saved:
                        window.set_layout(saved)
                    else:
                        window.set_layout({"cols": [0.0, 1.0], "rows": [0.0, 1.0], "cells": [[0, 0, 1, 1]]})
                else:
                    window.settings().erase("sil_scratchpad_saved_layout")
        except Exception as e:
            print(f"[RapscallionSILTools] Error collapsing split layout: {e}")

    def on_post_window_command(self, window, command_name, args):
        try:
            if command_name == "hide_panel":
                win_id = window.id()
                state = QUERY_BAR_STATE.get(win_id)
                if state and state.get("session") is not None:
                    sess = state.get("session")
                    if sess.get("ephemeral"):
                        release_session(sess)
                        state["session"] = None
        except Exception as e:
            print(f"[RapscallionSILTools] Error in on_post_window_command: {e}")

    def on_activated_async(self, view):
        try:
            if view and view.is_valid() and is_sil_or_csv_view(view):
                update_cache_status_indicator(view)
        except Exception as e:
            print(f"[RapscallionSILTools] Error in on_activated_async: {e}")

    def on_modified_async(self, view):
        try:
            if view and view.is_valid() and is_sil_or_csv_view(view):
                update_cache_status_indicator(view)
        except Exception as e:
            print(f"[RapscallionSILTools] Error in on_modified_async: {e}")

    def on_post_save_async(self, view):
        try:
            if view and view.is_valid() and is_sil_or_csv_view(view):
                update_cache_status_indicator(view)
        except Exception as e:
            print(f"[RapscallionSILTools] Error in on_post_save_async: {e}")

    def on_close(self, view):
        try:
            vid = view.id()
            SCRATCHPAD_PHANTOMS.pop(vid, None)
            QUERY_BAR_PHANTOMS.pop(vid, None)
            SIL_PROGRESS_PHANTOMS.pop(vid, None)
            evict_view_session(vid)
            for st in QUERY_BAR_STATE.values():
                if st and st.get("source_view_id") == vid and st.get("session") is not None:
                    release_session(st["session"])
                    st["session"] = None
        except Exception as e:
            print(f"[RapscallionSILTools] Error in on_close: {e}")


# ==============================================================================
# Feature: Markdown Table Result Formatter & Query Output Placement Toggles
# ==============================================================================

class SilToggleResultFormatCommand(sublime_plugin.TextCommand):
    """Toggles default query result format between CSV and Markdown table"""

    def is_visible(self):
        return is_sil_or_csv_view(self.view)

    def is_enabled(self):
        return is_sil_or_csv_view(self.view)

    def run(self, edit):
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        current_fmt = settings.get("default_result_format", "csv").lower()
        new_fmt = "markdown" if current_fmt == "csv" else "csv"
        settings.set("default_result_format", new_fmt)
        sublime.save_settings("RapscallionSILTools.sublime-settings")
        _refresh_active_query_bar_toolbar(self.view)
        sublime.status_message(f"Rapscallion Tools: SIL - Default result format set to {new_fmt.upper()}.")


def _refresh_active_query_bar_toolbar(view):
    window = view.window() if view else sublime.active_window()
    if window and window.is_valid():
        panel = window.find_output_panel(QUERY_BAR_PANEL_NAME)
        if panel and panel.is_valid():
            st = QUERY_BAR_STATE.get(window.id(), {})
            _render_query_bar_toolbar(
                window,
                panel,
                st.get("table_name") or panel.settings().get("sil_table_name", "DATA"),
                status_text=st.get("last_status", ""),
                is_error=st.get("is_error", False),
                was_truncated=st.get("was_truncated", False),
            )


def _rerun_results_view_query(window, results_view, max_rows_override=None):
    """Re-executes the stored SQL query for a Results tab with an optional max row override."""
    if not window or not results_view or not results_view.is_valid():
        return
    r_settings = results_view.settings()
    source_id = r_settings.get("sil_results_source_id")
    query = str(r_settings.get("sil_results_last_query") or "").strip()
    table_name = r_settings.get("sil_results_table_name") or "DATA"
    if not query or source_id is None:
        sublime.status_message("Rapscallion Tools: SIL - No source query found for this Results tab.")
        return

    settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    progress = SilProgressIndicator(results_view, "Executing SQL")
    progress.start()

    def _worker():
        cur_session = None
        try:
            source_view = None
            for w in sublime.windows():
                for v in w.views():
                    if v.id() == source_id:
                        source_view = v
                        break
                if source_view:
                    break

            if not source_view or not source_view.is_valid():
                sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - Source SIL/CSV file closed."), 0)
                return

            cur_session, _ = acquire_or_ingest_session(source_view, settings, progress)
            if not cur_session or not cur_session.get("conn"):
                release_session(cur_session)
                sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - Re-ingestion failed."), 0)
                return

            conn = cur_session["conn"]
            q_lock = cur_session.get("query_lock")
            start_time = time.time()
            headers, rows, was_truncated = _execute_bounded_query(
                conn,
                q_lock,
                query,
                settings,
                max_rows_override=max_rows_override,
                commit_mutating=is_mutating_sql(query),
            )
            release_session(cur_session)
            elapsed = round((time.time() - start_time) * 1000, 1)

            def _finish():
                progress.stop()
                if not window.is_valid():
                    return
                export_query_results(
                    window, table_name, headers, rows, elapsed,
                    query=query, source_view_id=source_id, truncated=was_truncated,
                )
                st = QUERY_BAR_STATE.get(window.id())
                if st and st.get("source_view_id") == source_id:
                    trunc_msg = f" (Truncated at {len(rows):,})" if was_truncated else ""
                    st["last_status"] = f"✓ {len(rows):,} row(s) in {elapsed} ms{trunc_msg}"
                    st["is_error"] = False
                    st["was_truncated"] = bool(was_truncated)
                    panel = window.find_output_panel(QUERY_BAR_PANEL_NAME)
                    if panel and panel.is_valid():
                        _render_query_bar_toolbar(
                            window, panel, table_name,
                            status_text=st["last_status"],
                            is_error=False,
                            was_truncated=was_truncated,
                        )

            sublime.set_timeout(_finish, 0)
        except SilIngestionCancelled:
            release_session(cur_session)
            sublime.set_timeout(
                lambda: progress.stop("Rapscallion Tools: SIL - Ingestion cancelled.", cancelled=True),
                0,
            )
        except Exception as e:
            release_session(cur_session)
            err_msg = str(e)
            sublime.set_timeout(lambda: progress.stop(error=True), 0)
            sublime.set_timeout(lambda: sublime.error_message(f"SQL Execution Error:\n{err_msg}"), 0)

    threading.Thread(target=_worker, daemon=True).start()


class SilSetMaxResultRowsCommand(sublime_plugin.TextCommand):
    """Selects max_result_rows from presets or custom input, with choice to Re-run Once or Save as Default."""

    PRESET_LIMITS = [
        (1000, "1,000 rows", "Fast preview sample"),
        (10000, "10,000 rows", "Compact subset"),
        (50000, "50,000 rows (Default)", "Balanced UI protection cap"),
        (100000, "100,000 rows", "Expanded result cap"),
        (250000, "250,000 rows", "Large extract cap"),
        (500000, "500,000 rows", "Very large extract cap"),
        (0, "Unlimited (0)", "Fetch all matching rows without truncation"),
    ]

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def _detect_query_context(self, window):
        view = self.view
        if view and view.is_valid():
            if view.settings().get("is_sil_query_bar") and _get_query_bar_sql(view).strip():
                return ("query_bar", view)
            if view.settings().get("is_sil_scratchpad"):
                return ("scratchpad", view)
            if view.settings().get("sil_results_last_query") and view.settings().get("sil_results_source_id") is not None:
                return ("results", view)
        if window and window.is_valid():
            if window.active_panel() == f"output.{QUERY_BAR_PANEL_NAME}":
                panel = window.find_output_panel(QUERY_BAR_PANEL_NAME)
                if panel and panel.is_valid() and _get_query_bar_sql(panel).strip():
                    return ("query_bar", panel)
        return (None, None)

    def _save_default_limit(self, settings, limit_val, window):
        settings.set("max_result_rows", int(limit_val))
        sublime.save_settings("RapscallionSILTools.sublime-settings")
        _refresh_active_query_bar_toolbar(self.view)
        if window and window.is_valid() and self.view and self.view.window() != window:
            panel = window.find_output_panel(QUERY_BAR_PANEL_NAME)
            if panel and panel.is_valid():
                _refresh_active_query_bar_toolbar(panel)

    def run(self, edit):
        window = (self.view.window() if self.view else None) or sublime.active_window()
        if not window:
            return

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        cur_limit = max(0, int(settings.get("max_result_rows", 50000) or 0))
        ctx_kind, ctx_view = self._detect_query_context(window)

        items = [
            [
                f"{title} {'(Active)' if limit_val == cur_limit else ''}".strip(),
                desc,
            ]
            for limit_val, title, desc in self.PRESET_LIMITS
        ]
        items.append(["Custom value…", f"Enter an exact integer row cap (0 = Unlimited; current: {cur_limit:,})"])

        def _restore_qbar_focus():
            if self.view and self.view.settings().get("is_sil_query_bar") and window.is_valid():
                window.focus_view(self.view)

        def _apply_chosen_limit(chosen_limit):
            display_lbl = "Unlimited (0)" if chosen_limit == 0 else f"{chosen_limit:,} rows"
            if ctx_kind is None or ctx_view is None:
                self._save_default_limit(settings, chosen_limit, window)
                sublime.status_message(f"Rapscallion Tools: SIL - Max result rows default set to {display_lbl}.")
                return

            scope_items = [
                [f"Re-run Once with {display_lbl}", "Runs active query now; leaves saved default unchanged"],
                [f"Save as Default ({display_lbl}) & Re-run", "Updates RapscallionSILTools.sublime-settings and re-runs"],
                [f"Save as Default ({display_lbl}) Only", "Updates setting without re-running"],
            ]

            def _on_scope_pick(scope_idx):
                if scope_idx == -1:
                    _restore_qbar_focus()
                    return
                if scope_idx in (1, 2):
                    self._save_default_limit(settings, chosen_limit, window)
                if scope_idx in (0, 1):
                    if ctx_kind == "query_bar" and ctx_view.is_valid():
                        ctx_view.run_command("sil_execute_query_bar", {"max_rows_override": chosen_limit})
                    elif ctx_kind == "scratchpad" and ctx_view.is_valid():
                        ctx_view.run_command("sil_execute_scratchpad", {"max_rows_override": chosen_limit})
                    elif ctx_kind == "results" and ctx_view.is_valid():
                        _rerun_results_view_query(window, ctx_view, max_rows_override=chosen_limit)
                else:
                    sublime.status_message(f"Rapscallion Tools: SIL - Max result rows default set to {display_lbl}.")
                    _restore_qbar_focus()

            window.show_quick_panel(scope_items, _on_scope_pick)

        def _on_preset_pick(idx):
            if idx == -1:
                _restore_qbar_focus()
                return
            if idx < len(self.PRESET_LIMITS):
                _apply_chosen_limit(self.PRESET_LIMITS[idx][0])
            else:
                def _on_custom_input(raw_val):
                    cleaned = str(raw_val or "").strip().replace(",", "")
                    if not cleaned:
                        _restore_qbar_focus()
                        return
                    try:
                        parsed = int(cleaned)
                        if parsed < 0:
                            raise ValueError("negative")
                    except Exception:
                        sublime.status_message(
                            "Rapscallion Tools: SIL - Invalid max result rows; enter a non-negative integer."
                        )
                        _restore_qbar_focus()
                        return
                    _apply_chosen_limit(parsed)

                window.show_input_panel(
                    "Max Result Rows (0 = Unlimited):",
                    str(cur_limit),
                    _on_custom_input,
                    None,
                    _restore_qbar_focus,
                )

        window.show_quick_panel(items, _on_preset_pick)


class SilSelectResultFormatCommand(sublime_plugin.TextCommand):
    """Selects query result format from CSV, Markdown, TSV, JSON, or SIL Subset Dump."""

    FORMAT_OPTIONS = [
        ("csv", "CSV (Comma-Separated)", "Outputs Results.csv with Rainbow CSV syntax"),
        ("markdown", "Markdown Table", "Outputs aligned GitHub-Flavored Markdown Results.md"),
        ("tsv", "TSV (Tab-Separated)", "Ideal for direct copy-paste into Excel / Google Sheets"),
        ("json", "JSON", "Structured JSON array (or object with query metadata)"),
        ("sil", "SIL Subset Dump", "Valid rainbow-highlighted @CREATE(...) .sil file"),
    ]

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def run(self, edit):
        window = (self.view.window() if self.view else None) or sublime.active_window()
        if not window:
            return
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        cur_fmt = str(settings.get("default_result_format", "csv")).strip().lower()
        items = [
            [
                f"{title} {'(Active)' if code == cur_fmt else ''}".strip(),
                desc,
            ]
            for code, title, desc in self.FORMAT_OPTIONS
        ]

        def _on_pick(idx):
            if idx != -1:
                chosen_code = self.FORMAT_OPTIONS[idx][0]
                settings.set("default_result_format", chosen_code)
                sublime.save_settings("RapscallionSILTools.sublime-settings")
                _refresh_active_query_bar_toolbar(self.view)
                sublime.status_message(f"Rapscallion Tools: SIL - Result format set to {chosen_code.upper()}.")
            panel = window.find_output_panel(QUERY_BAR_PANEL_NAME)
            if self.view and self.view.settings().get("is_sil_query_bar") and panel and panel.is_valid():
                window.focus_view(panel)

        window.show_quick_panel(items, _on_pick)


class SilSaveQueryCommand(sublime_plugin.TextCommand):
    """Saves / stars the active query bar, scratchpad, or last executed SQL under a custom name."""

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def run(self, edit):
        window = (self.view.window() if self.view else None) or sublime.active_window()
        if not window:
            return

        sql = ""
        if self.view and self.view.settings().get("is_sil_query_bar"):
            sql = _get_query_bar_sql(self.view).strip()
        elif self.view and self.view.settings().get("is_sil_scratchpad"):
            sel = self.view.sel()
            if sel and not sel[0].empty():
                sql = self.view.substr(sel[0]).strip()
            else:
                sql = self.view.substr(sublime.Region(0, self.view.size())).strip()
        if not sql:
            panel = window.find_output_panel(QUERY_BAR_PANEL_NAME)
            if panel and panel.is_valid():
                sql = _get_query_bar_sql(panel).strip()
        if not sql:
            sql = (SilSqliteQueryCommand.last_query or "").strip()

        if not sql:
            sublime.status_message("Rapscallion Tools: SIL - No SQL query found to save.")
            return

        default_name = "My Saved Query"

        def _on_name(name):
            if name and name.strip():
                save_named_query(name.strip(), sql)
                sublime.status_message(f"Rapscallion Tools: SIL - Saved query '{name.strip()}'.")
            if self.view and self.view.settings().get("is_sil_query_bar") and window.is_valid():
                window.focus_view(self.view)

        window.show_input_panel("Save SQL Query Name:", default_name, _on_name, None, None)


class SilDeleteSavedQueryCommand(sublime_plugin.TextCommand):
    """Deletes a starred/saved SQL query."""

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def run(self, edit):
        window = (self.view.window() if self.view else None) or sublime.active_window()
        if not window:
            return
        _ensure_query_store_loaded()
        if not SAVED_QUERIES:
            sublime.status_message("Rapscallion Tools: SIL - No saved queries to delete.")
            return

        snapshot = list(SAVED_QUERIES)
        items = [[f"★ {e['name']}", e["sql"]] for e in snapshot]

        def _on_pick(idx):
            if idx == -1:
                return
            name = snapshot[idx]["name"]
            if delete_named_query(name):
                sublime.status_message(f"Rapscallion Tools: SIL - Deleted saved query '{name}'.")

        window.show_quick_panel(items, _on_pick)


class SilCreateIndexCommand(sublime_plugin.TextCommand):
    """Creates an in-memory SQLite index on a chosen column in the cached session for fast lookups."""

    def is_visible(self):
        return is_sil_or_csv_view(self.view) or bool(self.view and self.view.settings().get("is_sil_query_bar"))

    def is_enabled(self):
        return self.is_visible()

    def run(self, edit):
        window = (self.view.window() if self.view else None) or sublime.active_window()
        if not window:
            return

        target_view = self.view
        if target_view and target_view.settings().get("is_sil_query_bar"):
            src_id = target_view.settings().get("sil_source_view_id")
            for w in sublime.windows():
                for v in w.views():
                    if v.id() == src_id:
                        target_view = v
                        break

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        progress = SilProgressIndicator(self.view, "Preparing Schema for Index")
        progress.start()

        def _prepare():
            session = None
            try:
                session, _ = acquire_or_ingest_session(target_view, settings, progress)
                if not session or not session.get("tables"):
                    release_session(session)
                    sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - No valid tables found."), 0)
                    return
                if session.get("ephemeral"):
                    release_session(session)
                    sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - Enable cache_sqlite_ingestion to retain indexes."), 0)
                    return

                tables = session["tables"]
                tname = list(tables.keys())[0]
                if self.view and self.view.settings().get("is_sil_query_bar"):
                    qbar_tbl = self.view.settings().get("sil_table_name")
                    if qbar_tbl in tables:
                        tname = qbar_tbl
                cols = tables[tname]
                indexed = session.setdefault("indexed_cols", set())
                col_types = _get_session_column_types(session).get(tname, {})
                sublime.set_timeout(lambda: progress.stop(), 0)

                items = [
                    [
                        f"{c} {'[INDEXED]' if (tname, c) in indexed else ''}".strip(),
                        f"Type: {col_types.get(c, 'TEXT')}",
                    ]
                    for c in cols
                ]

                def _on_pick(idx):
                    if idx == -1:
                        return
                    col = cols[idx]
                    threading.Thread(
                        target=self._build_index,
                        args=(session, tname, col),
                        daemon=True,
                    ).start()

                sublime.set_timeout(
                    lambda: window.show_quick_panel(items, _on_pick, flags=sublime.MONOSPACE_FONT),
                    0,
                )
            except SilIngestionCancelled:
                release_session(session)
                sublime.set_timeout(
                    lambda: progress.stop("Rapscallion Tools: SIL - Ingestion cancelled.", cancelled=True),
                    0,
                )
            except Exception as e:
                release_session(session)
                err_msg = str(e)
                sublime.set_timeout(lambda: progress.stop(error=True), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"Index Error:\n{err_msg}"), 0)

        threading.Thread(target=_prepare, daemon=True).start()

    def _build_index(self, session, table_name, col_name):
        conn = session.get("conn")
        q_lock = session.get("query_lock")
        safe_t = str(table_name).replace('"', '""')
        safe_c = str(col_name).replace('"', '""')
        idx_name = re.sub(r'[^\w]', '_', f"idx_{table_name}_{col_name}")
        sql = f'CREATE INDEX IF NOT EXISTS "{idx_name}" ON "{safe_t}" ("{safe_c}");'
        start_time = time.time()
        try:
            if q_lock:
                with q_lock:
                    conn.execute(sql)
                    conn.commit()
            else:
                conn.execute(sql)
                conn.commit()
            session.setdefault("indexed_cols", set()).add((table_name, col_name))
            elapsed = round((time.time() - start_time) * 1000, 1)
            sublime.set_timeout(
                lambda: sublime.status_message(f"Rapscallion Tools: SIL - Indexed {table_name}.{col_name} in {elapsed}ms."),
                0,
            )
        except Exception as e:
            err_msg = str(e)
            sublime.set_timeout(lambda: sublime.error_message(f"Index Creation Error:\n{err_msg}"), 0)


def build_table_profile(conn, table_name):
    """Computes column schema statistics (type, non-null, % null, distinct, min, max, sample)."""
    safe_t = str(table_name).replace('"', '""')
    info_rows = conn.execute(f'PRAGMA table_info("{safe_t}");').fetchall()
    total_rows = conn.execute(f'SELECT COUNT(*) FROM "{safe_t}";').fetchone()[0]

    headers = ["#", "Column", "Type", "Non-Null", "% Null", "Distinct", "Min", "Max", "Sample"]
    if not info_rows:
        return total_rows, headers, []

    cols_meta = [(row[0] + 1, row[1], row[2] or "TEXT") for row in info_rows]

    def _fmt_val(v, limit=50):
        if v is None:
            return ""
        s = str(v).replace("\r\n", " ").replace("\n", " ").strip()
        if len(s) > limit:
            return s[:limit - 3] + "..."
        return s

    profile_rows = []
    batch_size = 10
    for start in range(0, len(cols_meta), batch_size):
        chunk = cols_meta[start:start + batch_size]
        exprs = []
        for _, col_name, _ in chunk:
            safe_c = str(col_name).replace('"', '""')
            exprs.append(f'COUNT("{safe_c}")')
            exprs.append(f'COUNT(DISTINCT "{safe_c}")')
            exprs.append(f'MIN("{safe_c}")')
            exprs.append(f'MAX("{safe_c}")')
        agg_sql = f'SELECT {", ".join(exprs)} FROM "{safe_t}";'
        agg_vals = conn.execute(agg_sql).fetchone()

        for idx, (col_num, col_name, col_type) in enumerate(chunk):
            base = idx * 4
            non_null = agg_vals[base] or 0
            distinct_cnt = agg_vals[base + 1] or 0
            min_val = _fmt_val(agg_vals[base + 2])
            max_val = _fmt_val(agg_vals[base + 3])
            pct_null = round(((total_rows - non_null) * 100.0 / total_rows), 1) if total_rows > 0 else 0.0

            safe_c = str(col_name).replace('"', '""')
            sample_row = conn.execute(
                f'SELECT "{safe_c}" FROM "{safe_t}" WHERE "{safe_c}" IS NOT NULL AND "{safe_c}" != \'\' LIMIT 1;'
            ).fetchone()
            sample_val = _fmt_val(sample_row[0]) if sample_row else ""

            profile_rows.append([
                col_num,
                col_name,
                col_type,
                f"{non_null:,}",
                f"{pct_null}%",
                f"{distinct_cnt:,}",
                min_val,
                max_val,
                sample_val,
            ])

    return total_rows, headers, profile_rows


class SilTableProfileCommand(sublime_plugin.TextCommand):
    """Generates a 1-click Markdown schema & statistical column profile for the active SIL/CSV file."""

    def is_visible(self):
        return is_sil_or_csv_view(self.view)

    def is_enabled(self):
        return is_sil_or_csv_view(self.view) and self.view.size() > 0

    def run(self, edit):
        view = self.view
        window = view.window() or sublime.active_window()
        if not window:
            return

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        progress = SilProgressIndicator(view, "Profiling Table Schema")
        progress.start()

        def _prepare():
            session = None
            try:
                session, _ = acquire_or_ingest_session(view, settings, progress)
                if not session or not session.get("tables"):
                    release_session(session)
                    sublime.set_timeout(lambda: progress.stop("Rapscallion Tools: SIL - No valid data to profile."), 0)
                    return

                table_names = list(session["tables"].keys())
                multi_behavior = settings.get("multi_table_behavior", "prompt")
                summary = _format_progress_summary(session, progress.elapsed_seconds())
                sublime.set_timeout(lambda: progress.stop(summary=summary), 0)

                if len(table_names) > 1 and multi_behavior == "prompt":
                    def _on_pick(idx):
                        if idx == -1:
                            release_session(session)
                            return
                        threading.Thread(
                            target=self._run_profile,
                            args=(window, view, session, table_names[idx]),
                            daemon=True,
                        ).start()

                    sublime.set_timeout(lambda: window.show_quick_panel(table_names, _on_pick), 0)
                else:
                    self._run_profile(window, view, session, table_names[0])
            except SilIngestionCancelled:
                release_session(session)
                sublime.set_timeout(
                    lambda: progress.stop("Rapscallion Tools: SIL - Ingestion cancelled.", cancelled=True),
                    0,
                )
            except Exception as e:
                release_session(session)
                err_msg = str(e)
                sublime.set_timeout(lambda: progress.stop(error=True), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"Table Profile Failed:\n{err_msg}"), 0)

        threading.Thread(target=_prepare, daemon=True).start()

    def _run_profile(self, window, source_view, session, table_name):
        conn = session.get("conn")
        q_lock = session.get("query_lock")
        start_time = time.time()
        try:
            if q_lock:
                with q_lock:
                    total_rows, headers, rows = build_table_profile(conn, table_name)
            else:
                total_rows, headers, rows = build_table_profile(conn, table_name)
            release_session(session)
            elapsed = round((time.time() - start_time) * 1000, 1)

            fname = source_view.file_name() or source_view.name() or "Unsaved Buffer"
            size_kb = round(source_view.size() / 1024.0, 1)
            md_lines = [
                f"# Table Profile: `{table_name}`",
                "",
                f"- **Source:** `{os.path.basename(fname)}` ({size_kb:,} KB)",
                f"- **Total Rows:** {total_rows:,}",
                f"- **Columns:** {len(rows)}",
                f"- **Profiled In:** {elapsed} ms",
                "",
                format_as_markdown_table(headers, rows),
            ]
            content = "\n".join(md_lines)

            def _open_tab():
                if not window.is_valid():
                    return
                new_view = window.new_file()
                new_view.set_scratch(True)
                new_view.set_name(f"{table_name} Profile.md")
                for cand in ("Packages/Markdown/Markdown.sublime-syntax", "Packages/Markdown/MultiMarkdown.sublime-syntax"):
                    if sublime.find_resources(cand.split("/")[-1]):
                        try:
                            new_view.assign_syntax(cand)
                            break
                        except Exception:
                            continue
                else:
                    try:
                        new_view.assign_syntax("scope:text.html.markdown")
                    except Exception:
                        pass
                new_view.run_command("append", {"characters": content})
                sublime.status_message(f"Rapscallion Tools: SIL - Profiled {len(rows)} columns across {total_rows:,} rows in {elapsed}ms.")

            sublime.set_timeout(_open_tab, 0)
        except Exception as e:
            release_session(session)
            err_msg = str(e)
            sublime.set_timeout(lambda: sublime.error_message(f"Table Profile Error:\n{err_msg}"), 0)


class SilCycleQueryOutputPlacementCommand(sublime_plugin.TextCommand):
    """Cycles query_output_placement setting through 'header', 'footer', and 'none'."""

    def is_visible(self):
        return is_sil_or_csv_view(self.view)

    def is_enabled(self):
        return is_sil_or_csv_view(self.view)

    def run(self, edit):
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        current = str(settings.get("query_output_placement", "header")).strip().lower()
        order = ["header", "footer", "none"]
        next_mode = order[(order.index(current) + 1) % len(order)] if current in order else "header"
        settings.set("query_output_placement", next_mode)
        sublime.save_settings("RapscallionSILTools.sublime-settings")
        sublime.status_message(f"Rapscallion Tools: SIL - Query output placement set to '{next_mode}'.")


class SilToggleKeepQueryPanelOpenCommand(sublime_plugin.TextCommand):
    """Toggles whether the Alt+Q SQL query bar stays open after execution."""

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def run(self, edit):
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        new_val = not bool(settings.get("keep_query_panel_open", True))
        settings.set("keep_query_panel_open", new_val)
        sublime.save_settings("RapscallionSILTools.sublime-settings")
        state_lbl = "enabled" if new_val else "disabled"
        sublime.status_message(f"Rapscallion Tools: SIL - Keep query bar open {state_lbl}.")


class SilToggleReuseResultsTabCommand(sublime_plugin.TextCommand):
    """Toggles whether repeated queries reuse the active scratch Results tab."""

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def run(self, edit):
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        new_val = not bool(settings.get("reuse_results_tab", True))
        settings.set("reuse_results_tab", new_val)
        sublime.save_settings("RapscallionSILTools.sublime-settings")
        _refresh_active_query_bar_toolbar(self.view)
        state_lbl = "enabled" if new_val else "disabled"
        sublime.status_message(f"Rapscallion Tools: SIL - Reuse Results tab {state_lbl}.")


class SilClearCacheCommand(sublime_plugin.TextCommand):
    """Clears cached SQLite session for the active view (or all views if not a SIL/CSV view)."""

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def run(self, edit):
        if self.view and is_sil_or_csv_view(self.view):
            evict_view_session(self.view.id())
            update_cache_status_indicator(self.view)
            sublime.status_message("Rapscallion Tools: SIL - Cleared cached SQLite session for active file.")
        else:
            clear_all_sessions()
            sublime.status_message("Rapscallion Tools: SIL - Cleared all cached SQLite sessions.")


# ==============================================================================
# Pending SQL Updates: Diff Preview, Surgical Apply, Export Copy, Undo & Discard
# ==============================================================================

def _format_dml_action_label(verbs):
    if not verbs:
        return "Updated"
    last_v = verbs[-1]
    if last_v == "DELETE":
        return "Deleted"
    if last_v in ("INSERT", "REPLACE"):
        return "Inserted"
    return "Updated"


def _find_view_by_id(view_id):
    if view_id is None:
        return None
    for w in sublime.windows():
        for v in w.views():
            if v.id() == view_id and v.is_valid():
                return v
    return None


def _resolve_session_and_source(view):
    """Resolve `(session, source_view, window)` from a SIL/CSV view, Query Bar, or Scratchpad."""
    window = view.window() if view else sublime.active_window()
    cand_ids = []
    if view and view.is_valid():
        src_id = view.settings().get("sil_source_view_id")
        if src_id is not None:
            cand_ids.append(src_id)
        cand_ids.append(view.id())
    if window:
        qstate = QUERY_BAR_STATE.get(window.id())
        if qstate and qstate.get("source_view_id") is not None:
            cand_ids.append(qstate.get("source_view_id"))

    with _CACHE_LOCK:
        for vid in cand_ids:
            sess = SIL_DB_CACHE.get(vid)
            if sess and _is_conn_alive(sess.get("conn")):
                src_view = sess.get("source_view")
                if not src_view or not src_view.is_valid():
                    src_view = _find_view_by_id(vid)
                return sess, src_view, window

    if window:
        qstate = QUERY_BAR_STATE.get(window.id())
        if qstate and qstate.get("session") and _is_conn_alive(qstate["session"].get("conn")):
            sess = qstate["session"]
            src_view = _find_view_by_id(qstate.get("source_view_id")) or sess.get("source_view")
            return sess, src_view, window

    return None, None, window


def _sync_after_mutation_change(session, source_view, window, status_msg=None):
    """Refresh status bar badge and Query Bar toolbar after Undo/Discard/Apply."""
    settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    if source_view and source_view.is_valid():
        update_cache_status_indicator(source_view, settings)
    if window:
        qstate = QUERY_BAR_STATE.get(window.id())
        panel = window.find_output_panel(QUERY_BAR_PANEL_NAME)
        if panel and panel.is_valid():
            tbl = (qstate or {}).get("table_name") or (session or {}).get("table_name", "DATA")
            p_str = format_pending_badge((session or {}).get("pending_counts") or {})
            if status_msg:
                st_txt = status_msg
            elif p_str:
                st_txt = f"Pending: {p_str}"
            else:
                st_txt = "No pending updates"
            if qstate is not None:
                qstate["last_status"] = st_txt
                qstate["is_error"] = False
            _render_query_bar_toolbar(window, panel, tbl, status_text=st_txt, is_error=False)
    if status_msg:
        sublime.status_message(status_msg)


class SilPreviewUpdatesCommand(sublime_plugin.TextCommand):
    """Open a unified diff view showing pending in-cache SQL updates vs the source buffer."""

    def is_visible(self):
        sess, _, _ = _resolve_session_and_source(self.view)
        return bool(sess and sess.get("has_pending_updates"))

    def is_enabled(self):
        return self.is_visible()

    def run(self, edit):
        sess, src_view, window = _resolve_session_and_source(self.view)
        if not sess or not sess.get("has_pending_updates") or not src_view or not src_view.is_valid():
            sublime.status_message("Rapscallion Tools: SIL - No pending SQL updates to preview.")
            return
        window = window or sublime.active_window()
        if not window:
            return
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        src_text = src_view.substr(sublime.Region(0, src_view.size()))
        _, counts, diff_text = build_patched_source_text(src_text, sess, settings)
        if not diff_text:
            sublime.status_message("Rapscallion Tools: SIL - No text changes detected.")
            return

        p_str = format_pending_badge(counts)
        header = (
            f"# Rapscallion SIL Pending Updates Diff ({p_str})\n"
            f"# Apply with Ctrl+Alt+I, W | Undo with Ctrl+Alt+I, U\n\n"
        )
        diff_view = window.new_file()
        diff_view.set_scratch(True)
        diff_view.set_name(f"SIL Updates Diff ({p_str})")
        try:
            diff_view.assign_syntax("Packages/Diff/Diff.sublime-syntax")
        except Exception:
            pass
        diff_view.run_command("append", {"characters": header + diff_text})
        diff_view.set_read_only(True)
        diff_view.sel().clear()
        diff_view.sel().add(sublime.Region(0, 0))


class SilApplyUpdatesCommand(sublime_plugin.TextCommand):
    """Surgically apply pending cached SQL updates back into the open SIL/CSV/TSV source buffer."""

    def is_visible(self):
        sess, _, _ = _resolve_session_and_source(self.view)
        return bool(sess and sess.get("has_pending_updates"))

    def is_enabled(self):
        return self.is_visible()

    def run(self, edit, quiet=False):
        sess, src_view, window = _resolve_session_and_source(self.view)
        if not sess or not sess.get("has_pending_updates") or not src_view or not src_view.is_valid():
            if not quiet:
                sublime.status_message("Rapscallion Tools: SIL - No pending SQL updates to apply.")
            return
        window = window or src_view.window() or sublime.active_window()
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        src_text = src_view.substr(sublime.Region(0, src_view.size()))
        patched, counts, _ = build_patched_source_text(src_text, sess, settings)

        if patched != src_text:
            src_view.run_command("sil_replace_buffer_content", {"content": patched, "scroll_to_top": False})

        conn = sess.get("conn")
        q_lock = sess.get("query_lock")
        tables = sess.get("tables") or {}

        def _reset_session():
            new_order = {}
            for tbl in tables:
                rows = conn.execute(f"SELECT rowid FROM {_escape_sql_ident(tbl)} ORDER BY rowid;").fetchall()
                new_order[tbl] = [r[0] for r in rows]
            sess["rowid_order"] = new_order
            if sess.get("tracking_ready"):
                conn.execute("DELETE FROM temp._sil_change_log;")
                conn.commit()
            sess["update_stack"] = []
            refresh_pending_summary(sess)
            sess["change_count"] = src_view.change_count()
            sess["disk_sig"] = _get_view_disk_sig(src_view)
            # Recompute total row count in cache
            total_r = 0
            for tbl in tables:
                total_r += len(new_order.get(tbl) or [])
            sess["total_rows"] = total_r

        if q_lock:
            with q_lock:
                _reset_session()
        else:
            _reset_session()

        p_str = format_pending_badge(counts)
        msg = f"Rapscallion Tools: SIL - Applied SQL updates ({p_str}) to source buffer."
        _sync_after_mutation_change(sess, src_view, window, status_msg=None if quiet else msg)


class SilExportUpdatedCopyCommand(sublime_plugin.TextCommand):
    """Export pending cached SQL updates into a new scratch tab without modifying the source buffer."""

    def is_visible(self):
        sess, _, _ = _resolve_session_and_source(self.view)
        return bool(sess and sess.get("has_pending_updates"))

    def is_enabled(self):
        return self.is_visible()

    def run(self, edit):
        sess, src_view, window = _resolve_session_and_source(self.view)
        if not sess or not sess.get("has_pending_updates") or not src_view or not src_view.is_valid():
            sublime.status_message("Rapscallion Tools: SIL - No pending SQL updates to export.")
            return
        window = window or src_view.window() or sublime.active_window()
        if not window:
            return
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        src_text = src_view.substr(sublime.Region(0, src_view.size()))
        patched, counts, _ = build_patched_source_text(src_text, sess, settings)

        src_name = os.path.basename(src_view.file_name()) if src_view.file_name() else (src_view.name() or "Updated")
        stem, ext = os.path.splitext(src_name)
        if not ext:
            ext = ".sil" if sess.get("is_sil") else ".csv"
        out_view = window.new_file()
        out_view.set_scratch(True)
        out_view.set_name(f"{stem}_updated{ext}")
        try:
            syn = src_view.settings().get("syntax")
            if syn:
                out_view.assign_syntax(syn)
        except Exception:
            pass
        out_view.run_command("append", {"characters": patched})
        out_view.sel().clear()
        out_view.sel().add(sublime.Region(0, 0))
        out_view.set_viewport_position((0, 0), False)
        p_str = format_pending_badge(counts)
        sublime.status_message(f"Rapscallion Tools: SIL - Exported updated copy ({p_str}) to new tab.")


class SilUndoLastUpdateCommand(sublime_plugin.TextCommand):
    """Undo the most recent in-cache SQL update before applying to the source file."""

    def is_visible(self):
        sess, _, _ = _resolve_session_and_source(self.view)
        return bool(sess and (sess.get("update_stack") or []))

    def is_enabled(self):
        return self.is_visible()

    def run(self, edit):
        sess, src_view, window = _resolve_session_and_source(self.view)
        if not sess:
            sublime.status_message("Rapscallion Tools: SIL - No active SQLite cache session.")
            return
        reverted = undo_last_update(sess)
        if not reverted:
            sublime.status_message("Rapscallion Tools: SIL - Nothing to undo in SQLite cache.")
            return
        p_str = format_pending_badge(sess.get("pending_counts") or {})
        tail = f"Pending: {p_str}" if p_str else "No pending updates"
        msg = f"↶ Undid SQL update ({reverted.get('rowcount', 0)} row(s)) | {tail}"
        _sync_after_mutation_change(sess, src_view, window, status_msg=msg)


class SilDiscardUpdatesCommand(sublime_plugin.TextCommand):
    """Discard all pending in-cache SQL updates and restore clean source rows in SQLite."""

    def is_visible(self):
        sess, _, _ = _resolve_session_and_source(self.view)
        return bool(sess and sess.get("has_pending_updates"))

    def is_enabled(self):
        return self.is_visible()

    def run(self, edit, skip_confirm=False):
        sess, src_view, window = _resolve_session_and_source(self.view)
        if not sess or not sess.get("has_pending_updates"):
            sublime.status_message("Rapscallion Tools: SIL - No pending SQL updates to discard.")
            return
        if not skip_confirm:
            ok = sublime.ok_cancel_dialog(
                "Discard all pending in-cache SQL updates and restore clean table state?",
                "Discard Updates",
            )
            if not ok:
                return
        cnt = discard_all_updates(sess)
        msg = f"Discarded {cnt} pending SQL update batch(es)."
        _sync_after_mutation_change(sess, src_view, window, status_msg=msg)