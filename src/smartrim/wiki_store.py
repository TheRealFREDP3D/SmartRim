"""SQLite + FTS5 index over the curated wiki facts.

``memory/wiki_facts.yaml`` is the human-edited source of truth. The SQLite file
(``memory/wiki_facts.sqlite``) is a derived query index rebuilt with
``python -m smartrim.situation reindex`` (or lazily when the YAML is newer).

The store answers two questions the raw YAML list cannot answer cheaply:

* "what do we know about these wiki pages?" (the pages a run's phase and threats
  selected), used by the debrief bundle and the monitor's in-game say;
* "what do we know that mentions <query>?" (FTS5), used by the CLI.

Facts stay plain strings with a page citation so callers can paste them into a
prompt unchanged.
"""

import json
import logging
import os
import re
from dataclasses import dataclass

try:
    from smartrim import config
except ImportError:  # pragma: no cover - only when imported outside the package
    config = None

logger = logging.getLogger(__name__)

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULT_YAML_PATH = (
    config.WIKI_FACTS_FILE if config else os.path.join(_BASE_DIR, "memory", "wiki_facts.yaml")
)
# Keep the derived index next to the YAML source, whatever BASE_DIR resolves to.
DEFAULT_SQLITE_PATH = os.path.join(os.path.dirname(DEFAULT_YAML_PATH), "wiki_facts.sqlite")


@dataclass(frozen=True)
class WikiFact:
    """One curated fact and the wiki page(s) it was verified against."""

    text: str
    pages: tuple[str, ...] = ()
    status: str = "verified"

    @property
    def verified(self) -> bool:
        return self.status == "verified"

    @property
    def page(self) -> str:
        """Primary cited page (the first one), or '' for an uncited fact."""
        return self.pages[0] if self.pages else ""

    def citation(self) -> str:
        """``text (wiki:Page)``, matching the debrief bundle's existing format."""
        if not self.pages:
            return self.text
        return f"{self.text} (wiki:{', wiki:'.join(self.pages)})"


def _pages_of(entry) -> tuple[str, ...]:
    source = entry.get("source_page")
    if isinstance(source, str):
        return (source.strip(),) if source.strip() else ()
    if isinstance(source, (list, tuple)):
        return tuple(str(page).strip() for page in source if str(page).strip())
    return ()


def load_facts(path=None) -> list[WikiFact]:
    """Load the YAML source. Missing file, missing PyYAML, or bad YAML -> []."""
    path = path or DEFAULT_YAML_PATH
    try:
        import yaml
    except ImportError:
        logger.warning("PyYAML not installed; no curated wiki facts available")
        return []

    if not os.path.exists(path):
        logger.warning("Wiki facts file not found: %s", path)
        return []

    try:
        with open(path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or []
    except (OSError, yaml.YAMLError) as exc:
        logger.error("Failed to load wiki facts: %s", exc)
        return []

    facts = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        text = str(entry.get("text", "")).strip()
        if not text:
            continue
        facts.append(
            WikiFact(
                text=text,
                pages=_pages_of(entry),
                status=str(entry.get("status", "unverified")).strip() or "unverified",
            )
        )
    return facts


def _fts_match(query: str) -> str:
    """Turn free text into a safe FTS5 expression (quoted tokens, OR'ed)."""
    tokens = re.findall(r"[A-Za-z0-9_]+", query or "")
    return " OR ".join(f'"{token}"' for token in tokens)


class WikiFactStore:
    """SQLite-backed fact index with structured page lookup + FTS5 search."""

    def __init__(self, yaml_path: str = DEFAULT_YAML_PATH, db_path: str = DEFAULT_SQLITE_PATH):
        self.yaml_path = yaml_path
        self.db_path = db_path
        self._conn = None

    def _get_conn(self):
        if self._conn is None:
            import sqlite3

            os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
            self._conn = sqlite3.connect(self.db_path, timeout=30.0)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def _create_schema(self, cursor) -> None:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY,
                text TEXT NOT NULL,
                page TEXT NOT NULL,
                pages_json TEXT NOT NULL,
                status TEXT NOT NULL,
                verified INTEGER NOT NULL
            )
            """
        )
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_fact_verified ON facts(verified)")
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS fact_pages (
                fact_id INTEGER NOT NULL,
                page TEXT NOT NULL
            )
            """
        )
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_fact_pages_page ON fact_pages(page)")
        cursor.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS fact_fts USING fts5(
                fact_id UNINDEXED,
                text,
                page
            )
            """
        )

    def _init_schema(self) -> None:
        conn = self._get_conn()
        self._create_schema(conn.cursor())
        conn.commit()

    def reindex(self, verbose: bool = True) -> int:
        """Transactionally rebuild the index from the YAML source. Returns row count."""
        facts = load_facts(self.yaml_path)
        conn = self._get_conn()
        cursor = conn.cursor()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._create_schema(cursor)
            cursor.execute("DELETE FROM fact_fts")
            cursor.execute("DELETE FROM fact_pages")
            cursor.execute("DELETE FROM facts")
            for fact_id, fact in enumerate(facts, start=1):
                cursor.execute(
                    """
                    INSERT INTO facts (id, text, page, pages_json, status, verified)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        fact_id,
                        fact.text,
                        fact.page,
                        json.dumps(list(fact.pages)),
                        fact.status,
                        1 if fact.verified else 0,
                    ),
                )
                for page in fact.pages:
                    cursor.execute(
                        "INSERT INTO fact_pages (fact_id, page) VALUES (?, ?)",
                        (fact_id, page.strip().lower()),
                    )
                cursor.execute(
                    "INSERT INTO fact_fts (fact_id, text, page) VALUES (?, ?, ?)",
                    (fact_id, fact.text, " ".join(fact.pages)),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        if verbose:
            print(f"indexed {len(facts)} wiki facts -> {self.db_path}")
        return len(facts)

    def _ensure_fresh(self) -> None:
        """Rebuild when the DB is missing/empty or the YAML source is newer."""
        try:
            if not os.path.exists(self.db_path):
                self.reindex(verbose=False)
                return
            if os.path.exists(self.yaml_path) and (
                os.path.getmtime(self.yaml_path) > os.path.getmtime(self.db_path)
            ):
                self.reindex(verbose=False)
                return
            conn = self._get_conn()
            row = conn.execute("SELECT COUNT(*) AS n FROM facts").fetchone()
            if row is not None and row["n"] == 0 and load_facts(self.yaml_path):
                self.reindex(verbose=False)
        except Exception:
            logger.debug("wiki fact index refresh failed", exc_info=True)

    def retrieve(
        self,
        pages=None,
        query: str | None = None,
        limit: int = 8,
        verified_only: bool = True,
    ) -> list[WikiFact]:
        """Return facts for ``pages`` and/or ranked by ``query``.

        ``pages`` is a case-insensitive list of wiki page names (a fact matches
        if any of its cited pages is listed). With both arguments the page filter
        narrows the FTS hits while keeping the FTS order.
        """
        if limit <= 0:
            return []
        self._ensure_fresh()
        self._init_schema()
        conn = self._get_conn()
        cursor = conn.cursor()

        wanted_pages = [str(page).strip().lower() for page in (pages or []) if str(page).strip()]
        fts_ids = None
        if query and query.strip():
            match = _fts_match(query)
            if not match:
                return []
            cursor.execute(
                "SELECT fact_id FROM fact_fts WHERE fact_fts MATCH ? ORDER BY rank",
                (match,),
            )
            fts_ids = [row["fact_id"] for row in cursor.fetchall()]
            if not fts_ids:
                return []

        if wanted_pages:
            marks = ",".join("?" * len(wanted_pages))
            cursor.execute(
                f"SELECT fact_id, page FROM fact_pages WHERE page IN ({marks})",
                wanted_pages,
            )
            if fts_ids is None:
                # No search text: prefer facts for the highest-ranked page
                # (callers pass pages best-first), then index order.
                rank = {page: i for i, page in enumerate(wanted_pages)}
                best: dict[int, int] = {}
                for row in cursor.fetchall():
                    fact_id = row["fact_id"]
                    page_rank = rank[row["page"]]
                    if fact_id not in best or page_rank < best[fact_id]:
                        best[fact_id] = page_rank
                ids = sorted(best, key=lambda fact_id: (best[fact_id], fact_id))[:limit]
            else:
                # Keep FTS order, drop hits outside the selected pages.
                page_ids = {row["fact_id"] for row in cursor.fetchall()}
                ids = [fact_id for fact_id in fts_ids if fact_id in page_ids][:limit]
            if not ids:
                return []
            marks = ",".join("?" * len(ids))
            cursor.execute(
                f"SELECT id, text, pages_json, status FROM facts WHERE id IN ({marks})",
                ids,
            )
            by_id = {row["id"]: row for row in cursor.fetchall()}
            rows = [by_id[fact_id] for fact_id in ids if fact_id in by_id]
        elif fts_ids is not None:
            ids = fts_ids[:limit]
            marks = ",".join("?" * len(ids))
            cursor.execute(
                f"SELECT id, text, pages_json, status FROM facts WHERE id IN ({marks})",
                ids,
            )
            by_id = {row["id"]: row for row in cursor.fetchall()}
            rows = [by_id[fact_id] for fact_id in ids if fact_id in by_id]
        else:
            clause = "WHERE verified = 1" if verified_only else ""
            cursor.execute(
                f"SELECT id, text, pages_json, status FROM facts {clause} ORDER BY id LIMIT ?",
                (limit,),
            )
            rows = cursor.fetchall()

        facts = [
            WikiFact(
                text=row["text"],
                pages=tuple(json.loads(row["pages_json"] or "[]")),
                status=row["status"],
            )
            for row in rows
        ]
        if verified_only:
            facts = [fact for fact in facts if fact.verified]
        return facts

    def count(self, verified_only: bool = False) -> int:
        self._ensure_fresh()
        self._init_schema()
        clause = "WHERE verified = 1" if verified_only else ""
        row = self._get_conn().execute(f"SELECT COUNT(*) AS n FROM facts {clause}").fetchone()
        return int(row["n"]) if row is not None else 0

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


_STORE: WikiFactStore | None = None


def get_store() -> WikiFactStore:
    """Process-wide store (lazy: nothing is read or written until first use)."""
    global _STORE
    if _STORE is None:
        _STORE = WikiFactStore()
    return _STORE
