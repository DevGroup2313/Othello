"""Stage 1 orchestration: fetch the chosen sources, store what they return, log the run."""

from __future__ import annotations

import sqlite3
from typing import Callable

import httpx

from . import audit
from .collectors import FetchResult
from .collectors.gdelt import fetch_gdelt
from .collectors.importers import parse_rows, read_csv
from .collectors.rss import fetch_rss
from .ingest import ingest_records
from .netguard import OfflineModeError, make_client
from .runs import finish_run, record_source_result, start_run
from .settings import is_offline
from .sources import import_source, save_fetch_state, sources_for_profile
from .util import now_iso

Progress = Callable[[int, int, str], None]


def _noop(done: int, total: int, message: str) -> None:
    return None


def collect(conn: sqlite3.Connection, *, profile: dict, user: dict | None, trigger: str,
            source_ids: list[int] | None = None, client_factory=make_client,
            progress: Progress = _noop, job_id: int | None = None,
            gdelt_sleep: Callable[[float], None] | None = None) -> dict:
    offline = is_offline(conn)
    sources = sources_for_profile(conn, profile, source_ids)
    run_id = start_run(conn, kind="collect", trigger=trigger, user=user, profile_id=profile["id"], job_id=job_id)
    totals = {"sources": len(sources), "fetched": 0, "new": 0, "duplicates": 0, "rejected": 0}
    errors: list[dict] = []
    new_ids: list[int] = []
    if offline:
        errors.append({"source": None, "error": "Offline mode is on, so no sources were fetched. "
                                                 "Imports still work."})
        sources = []
    client = client_factory(offline=offline)
    try:
        for index, source in enumerate(sources):
            progress(index, len(sources), f"Fetching {source['name']}")
            started = now_iso()
            try:
                if source["kind"] == "rss":
                    result = fetch_rss(source, client)
                else:
                    kwargs = {"sleep": gdelt_sleep} if gdelt_sleep else {}
                    result = fetch_gdelt(source, client, **kwargs)
            except OfflineModeError as exc:
                result = FetchResult(error=str(exc))
            except httpx.HTTPError as exc:
                result = FetchResult(error=f"Network error: {exc.__class__.__name__}: {exc}")
            stats = {"fetched": 0, "new": 0, "duplicates": 0, "rejected": 0, "new_ids": []}
            if result.records:
                stats = ingest_records(conn, source=source, records=result.records, run_id=run_id,
                                       kind="article")
            for key in ("fetched", "new", "duplicates", "rejected"):
                totals[key] += stats[key]
            new_ids.extend(stats["new_ids"])
            record_source_result(conn, run_id, source["id"], started_at=started, fetched=stats["fetched"],
                                 new_items=stats["new"], duplicates=stats["duplicates"],
                                 rejected=stats["rejected"], error=result.error)
            if result.not_modified:
                status = "unchanged since last fetch"
            elif result.error:
                status = f"error: {result.error}"
            else:
                status = f"ok: {stats['new']} new of {stats['fetched']}"
                if result.notice:
                    status += f" ({result.notice})"
            save_fetch_state(conn, source["id"], result.state, status)
            if result.error:
                errors.append({"source": source["name"], "source_id": source["id"], "error": result.error})
        progress(len(sources), len(sources), "Collection finished")
    finally:
        client.close()
    if not errors:
        status = "ok"
    elif totals["new"] or totals["fetched"] or (sources and len(errors) < len(sources)):
        status = "partial"
    else:
        status = "failed"
    finish_run(conn, run_id, status=status, stats=totals, errors=errors)
    audit.record(conn, stage="collection", action="collection_run", user=user, target_type="run",
                 target_id=run_id, details={"trigger": trigger, "offline": offline, "status": status,
                                            **totals, "errors": errors})
    return {"run_id": run_id, "status": status, **totals, "errors": errors, "new_ids": new_ids}


def import_items(conn: sqlite3.Connection, *, kind: str, user: dict | None, csv_text: str | None = None,
                 rows: list[dict] | None = None) -> dict:
    """Import articles or social posts from CSV text or form rows. Works offline."""
    if kind not in ("article", "social"):
        raise ValueError("kind must be article or social")
    if csv_text is not None:
        rows = read_csv(csv_text)
    rows = rows or []
    records, errors = parse_rows(rows, kind)
    source = import_source(conn, "article_import" if kind == "article" else "social_import")
    run_id = start_run(conn, kind=f"import_{kind}", trigger="manual", user=user)
    stats = ingest_records(conn, source=source, records=records, run_id=run_id, kind=kind)
    for message in stats["errors"]:
        errors.append({"row": None, "error": message})
    record_source_result(conn, run_id, source["id"], started_at=now_iso(), fetched=len(rows),
                         new_items=stats["new"], duplicates=stats["duplicates"],
                         rejected=len(errors), error=None)
    status = "ok" if not errors else ("partial" if stats["new"] or stats["duplicates"] else "failed")
    totals = {"rows": len(rows), "new": stats["new"], "duplicates": stats["duplicates"], "rejected": len(errors)}
    finish_run(conn, run_id, status=status, stats=totals, errors=errors)
    audit.record(conn, stage="collection", action=f"{kind}_import", user=user, target_type="run",
                 target_id=run_id, details={**totals, "errors": errors[:50]})
    return {"run_id": run_id, "status": status, **totals, "errors": errors, "new_ids": stats["new_ids"]}
