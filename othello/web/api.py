"""The JSON API used by the interface. Each endpoint is a thin wrapper around
the modules that do the work; the rules live there, not here."""

from __future__ import annotations

import hashlib
import hmac
import io
import mimetypes
import sqlite3
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Body, Depends, Query, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse, Response as RawResponse

from .. import __version__, audit, engine as engine_mod, events, items as items_mod, jobs, reading, social_rank, stories, tuning
from ..backup import backup_now, list_backups
from ..collect import import_items
from ..db import all_rows, one, tx
from ..independence import LABELS
from ..languages import language_choices
from ..models import keys
from ..models.service import MODEL_SUGGESTIONS, PROVIDER_LABELS, provider_status, spending_summary
from ..pipeline import STAGES, stage_overview
from ..processing import dedup, entities as entities_mod, translate as translate_mod
from ..runs import get_run, list_runs
from ..settings import (ARTICLE_PAGE_CHOICES, CHECKPOINT_STAGES, MODE_CHOICES, PRESETS, READER_TYPES, TASK_PROVIDERS,
                        active_profile, all_app_settings, create_profile,
                        delete_profile, get_profile, is_offline, list_profiles, set_active_profile, set_app_setting,
                        update_profile)
from ..sources import create_source, delete_source, get_source, list_sources, update_source
from ..users import (admin_update_user, any_users, authenticate, change_password, create_session, create_user,
                     end_session, list_users, public, session_user)

router = APIRouter()
COOKIE = "othello_session"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


class NotSignedIn(PermissionError):
    """No valid session: the interface shows the sign-in screen."""


class Ctx:
    def __init__(self, request: Request, conn: sqlite3.Connection, user: dict, csrf: str):
        self.request, self.conn, self.user, self.csrf = request, conn, user, csrf

    @property
    def profile(self) -> dict:
        return active_profile(self.conn, self.user)

    @property
    def factory(self):
        return self.request.app.state.factory

    @property
    def config(self):
        return self.request.app.state.config


def get_conn(request: Request):
    conn = request.app.state.database.connect()
    try:
        yield conn
    finally:
        conn.close()


def auth(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> Ctx:
    found = session_user(conn, request.cookies.get(COOKIE))
    if found is None:
        raise NotSignedIn("Please sign in.")
    user, csrf = found
    if request.method not in SAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(sent, csrf):
            raise PermissionError("The security check failed. Reload the page and try again.")
    return Ctx(request, conn, user, csrf)


def admin(ctx: Ctx = Depends(auth)) -> Ctx:
    if ctx.user["role"] != "admin":
        raise PermissionError("Only an admin can do this.")
    return ctx


def body(payload: dict | None) -> dict:
    return payload or {}


def _start_session(response: Response, conn: sqlite3.Connection, user: dict) -> None:
    token, _ = create_session(conn, user["id"])
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=False, path="/",
                        max_age=14 * 24 * 3600)


# ------------------------------------------------------------------ sign-in


@router.get("/status")
def status(conn: sqlite3.Connection = Depends(get_conn)):
    return {"setup_needed": not any_users(conn), "version": __version__}


@router.post("/setup")
def setup(response: Response, payload: dict | None = Body(None), conn: sqlite3.Connection = Depends(get_conn)):
    if any_users(conn):
        raise PermissionError("Othello is already set up. Sign in instead.")
    data = body(payload)
    user = create_user(conn, username=data.get("username", ""), display_name=data.get("display_name", ""),
                       password=data.get("password", ""), role="admin")
    _start_session(response, conn, user)
    return {"ok": True}


@router.post("/login")
def login(response: Response, payload: dict | None = Body(None), conn: sqlite3.Connection = Depends(get_conn)):
    data = body(payload)
    user = authenticate(conn, data.get("username", ""), data.get("password", ""))
    if user is None:
        time.sleep(0.5)  # slows down password guessing
        raise PermissionError("Wrong user name or password.")
    _start_session(response, conn, user)
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response, ctx: Ctx = Depends(auth)):
    end_session(ctx.conn, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(ctx: Ctx = Depends(auth)):
    profile = ctx.profile
    return {"user": public(ctx.user), "csrf": ctx.csrf, "profile": profile, "offline": is_offline(ctx.conn),
            "spending": spending_summary(ctx.conn), "version": __version__,
            "desktop": bool(getattr(ctx.request.app.state, "desktop", False))}


@router.post("/me/password")
def my_password(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    change_password(ctx.conn, user=ctx.user, old_password=data.get("old_password", ""),
                    new_password=data.get("new_password", ""))
    return {"ok": True}


# ------------------------------------------------------------------ users (admin)


@router.get("/users")
def users_list(ctx: Ctx = Depends(admin)):
    return list_users(ctx.conn)


@router.post("/users")
def users_create(payload: dict | None = Body(None), ctx: Ctx = Depends(admin)):
    data = body(payload)
    user = create_user(ctx.conn, username=data.get("username", ""), display_name=data.get("display_name", ""),
                       password=data.get("password", ""), role=data.get("role", "editor"), actor=ctx.user)
    return public(user)


@router.patch("/users/{user_id}")
def users_update(user_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(admin)):
    data = body(payload)
    return admin_update_user(ctx.conn, actor=ctx.user, user_id=user_id, role=data.get("role"),
                             disabled=data.get("disabled"), password=data.get("password") or None,
                             display_name=data.get("display_name"))


# ------------------------------------------------------------------ options, profiles, settings


@router.get("/options")
def options(ctx: Ctx = Depends(auth)):
    return {"modes": MODE_CHOICES, "checkpoints": CHECKPOINT_STAGES, "stages": STAGES,
            "providers": PROVIDER_LABELS, "suggestions": MODEL_SUGGESTIONS, "languages": language_choices(),
            "labels": LABELS, "presets": [{"key": p["key"], "name": p["name"]} for p in PRESETS],
            "entity_types": list(entities_mod.ENTITY_TYPES), "input_methods": list(stories.INPUT_METHODS),
            "reader_types": READER_TYPES, "article_pages": ARTICLE_PAGE_CHOICES, "task_providers": TASK_PROVIDERS}


@router.get("/profiles")
def profiles_list(ctx: Ctx = Depends(auth)):
    return list_profiles(ctx.conn, ctx.user)


@router.post("/profiles")
def profiles_create(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return create_profile(ctx.conn, ctx.user, data.get("name", ""), data.get("base_profile_id"),
                          data.get("description", ""))


@router.get("/profiles/{profile_id}")
def profiles_get(profile_id: int, ctx: Ctx = Depends(auth)):
    prof = get_profile(ctx.conn, profile_id)
    if prof is None or not (prof["is_builtin"] or prof["owner_user_id"] == ctx.user["id"]):
        raise LookupError("profile not found")
    return prof


@router.put("/profiles/{profile_id}")
def profiles_update(profile_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return update_profile(ctx.conn, ctx.user, profile_id, name=data.get("name"), description=data.get("description"),
                          settings=data.get("settings"))


@router.delete("/profiles/{profile_id}")
def profiles_delete(profile_id: int, ctx: Ctx = Depends(auth)):
    delete_profile(ctx.conn, ctx.user, profile_id)
    return {"ok": True}


@router.post("/profiles/{profile_id}/activate")
def profiles_activate(profile_id: int, ctx: Ctx = Depends(auth)):
    return set_active_profile(ctx.conn, ctx.user, profile_id)


@router.get("/settings")
def settings_get(ctx: Ctx = Depends(auth)):
    data = {"app": all_app_settings(ctx.conn), "spending": spending_summary(ctx.conn)}
    if ctx.user["role"] == "admin":
        data["keys"] = keys.key_status(ctx.conn)
        data["data_dir"] = str(ctx.config.data_dir)
    return data


@router.put("/settings/{key}")
def settings_put(key: str, payload: dict | None = Body(None), ctx: Ctx = Depends(admin)):
    try:
        value = set_app_setting(ctx.conn, key, body(payload).get("value"), ctx.user)
    except KeyError:
        raise ValueError(f"unknown setting: {key}") from None
    return {"key": key, "value": value}


@router.put("/keys/{provider}")
def keys_put(provider: str, payload: dict | None = Body(None), ctx: Ctx = Depends(admin)):
    return keys.set_api_key(ctx.conn, provider, body(payload).get("key", ""), ctx.user)


@router.delete("/keys/{provider}")
def keys_delete(provider: str, ctx: Ctx = Depends(admin)):
    keys.delete_api_key(ctx.conn, provider, ctx.user)
    return keys.key_status(ctx.conn)


@router.get("/models/status")
def models_status(ctx: Ctx = Depends(auth)):
    return provider_status(ctx.conn)


# ------------------------------------------------------------------ the desktop app

def _desktop(ctx: Ctx):
    if not getattr(ctx.request.app.state, "desktop", False):
        raise PermissionError("This works only in the Othello app.")
    return ctx.request.app.state


@router.post("/desktop/save")
def desktop_save(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    """Save a file the person asked for (an export, a template) in their Downloads folder."""
    from ..desktop import save_to_downloads

    _desktop(ctx)
    data = body(payload)
    text = data.get("text")
    if not isinstance(text, str):
        raise ValueError("Nothing to save.")
    path = save_to_downloads(str(data.get("name") or "othello.txt"), text.encode("utf-8"))
    return {"path": str(path)}


@router.post("/desktop/choose-folder")
def desktop_choose_folder(ctx: Ctx = Depends(auth)):
    import webview

    state = _desktop(ctx)
    if state.window is None:
        raise ValueError("The window is not open yet.")
    chosen = state.window.create_file_dialog(webview.FileDialog.FOLDER)
    return {"path": chosen[0] if chosen else None}


# ------------------------------------------------------------------ built-in engine and its models

@router.get("/engine")
def engine_status(version: bool = False, ctx: Ctx = Depends(auth)):
    return engine_mod.manager().status(with_version=version)


@router.post("/engine/download")
def engine_download(payload: dict | None = Body(None), ctx: Ctx = Depends(admin)):
    data = body(payload)
    models = data.get("models") or None
    if models is not None and not isinstance(models, list):
        raise ValueError("models must be a list")
    result = engine_mod.manager().start_download(models, offline=is_offline(ctx.conn), user=ctx.user)
    audit.record(ctx.conn, stage="settings", action="model_download_started", user=ctx.user,
                 details={"models": result.get("models"), "bytes": result.get("total")})
    return result


@router.post("/engine/cancel")
def engine_cancel(ctx: Ctx = Depends(admin)):
    engine_mod.manager().cancel_download()
    return {"ok": True}


@router.delete("/engine/models/{model_id}")
def engine_delete(model_id: str, ctx: Ctx = Depends(admin)):
    engine_mod.manager().delete_model(model_id, user=ctx.user)
    return {"ok": True}


@router.get("/model-calls")
def model_calls(limit: int = 50, ctx: Ctx = Depends(auth)):
    return all_rows(ctx.conn, "SELECT id, task, provider, model, model_version, is_local, input_tokens, output_tokens,"
                              " cost_usd, duration_ms, status, error, created_at FROM model_calls ORDER BY id DESC LIMIT ?",
                    (max(1, min(limit, 500)),))


@router.get("/model-calls/{call_id}")
def model_call(call_id: int, ctx: Ctx = Depends(auth)):
    row = one(ctx.conn, "SELECT * FROM model_calls WHERE id = ?", (call_id,))
    if row is None:
        raise LookupError("model call not found")
    return row


# ------------------------------------------------------------------ sources and imports


@router.get("/sources")
def sources_list(ctx: Ctx = Depends(auth)):
    return list_sources(ctx.conn)


@router.post("/sources")
def sources_create(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return create_source(ctx.conn, ctx.user, data.get("kind", ""), data)


@router.put("/sources/{source_id}")
def sources_update(source_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    return update_source(ctx.conn, ctx.user, source_id, body(payload))


@router.delete("/sources/{source_id}")
def sources_delete(source_id: int, ctx: Ctx = Depends(auth)):
    delete_source(ctx.conn, ctx.user, source_id)
    return {"ok": True}


@router.post("/sources/{source_id}/run")
def sources_run(source_id: int, ctx: Ctx = Depends(auth)):
    source = get_source(ctx.conn, source_id)
    if source is None or source["kind"] not in ("rss", "gdelt"):
        raise LookupError("feed or search not found")
    return jobs.enqueue(ctx.conn, kind="collect", user=ctx.user, profile_id=ctx.profile["id"],
                        params={"stage": "collection", "source_ids": [source_id]})


@router.get("/outlets")
def outlets_list(ctx: Ctx = Depends(auth)):
    return all_rows(ctx.conn, "SELECT o.*, (SELECT COUNT(*) FROM items i WHERE i.outlet_id = o.id) AS items"
                              " FROM outlets o ORDER BY items DESC, o.domain")


@router.put("/outlets/{outlet_id}")
def outlets_update(outlet_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    outlet = one(ctx.conn, "SELECT * FROM outlets WHERE id = ?", (outlet_id,))
    if outlet is None:
        raise LookupError("outlet not found")
    changes = {}
    for key in ("name", "owner_group", "country"):
        if key in data:
            value = (str(data[key] or "").strip()[:200]) or None
            if value != outlet[key]:
                changes[key] = value
    if "is_wire" in data and int(bool(data["is_wire"])) != outlet["is_wire"]:
        changes["is_wire"] = int(bool(data["is_wire"]))
    if changes:
        with tx(ctx.conn):
            sets = ", ".join(f"{k} = ?" for k in changes)
            ctx.conn.execute(f"UPDATE outlets SET {sets} WHERE id = ?", (*changes.values(), outlet_id))
            audit.record(ctx.conn, stage="collection", action="outlet_updated", user=ctx.user, target_type="outlet",
                         target_id=outlet_id, details={k: {"old": outlet[k], "new": v} for k, v in changes.items()})
    return one(ctx.conn, "SELECT * FROM outlets WHERE id = ?", (outlet_id,))


@router.post("/import/{kind}")
def import_data(kind: str, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    if kind not in ("article", "social"):
        raise LookupError("import kind must be article or social")
    return import_items(ctx.conn, kind=kind, user=ctx.user, csv_text=data.get("csv"), rows=data.get("rows"))


# ------------------------------------------------------------------ runs, jobs, pipeline, schedules


@router.get("/runs")
def runs_list(limit: int = 30, ctx: Ctx = Depends(auth)):
    return list_runs(ctx.conn, limit)


@router.get("/runs/{run_id}")
def runs_get(run_id: int, ctx: Ctx = Depends(auth)):
    run = get_run(ctx.conn, run_id)
    if run is None:
        raise LookupError("run not found")
    return run


@router.get("/pipeline")
def pipeline_view(ctx: Ctx = Depends(auth)):
    profile = ctx.profile
    return {"profile": {"id": profile["id"], "name": profile["name"], "is_builtin": profile["is_builtin"]},
            "stages": stage_overview(ctx.conn, profile), "jobs": jobs.list_jobs(ctx.conn, active_only=True),
            "recent_jobs": jobs.list_jobs(ctx.conn, limit=8), "offline": is_offline(ctx.conn)}


@router.post("/jobs")
def jobs_create(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    kind = data.get("kind", "pipeline")
    params: dict = {}
    if kind == "stage":
        params["stage"] = data.get("stage")
    elif kind == "draft":
        stories.get_story(ctx.conn, int(data.get("story_id", 0)), ctx.user)  # checks access
        params["story_id"] = int(data["story_id"])
    elif kind == "tuning":
        tuning.get_set(ctx.conn, int(data.get("set_id", 0)))
        params["set_id"] = int(data["set_id"])
    elif kind != "pipeline":
        raise ValueError("unknown job kind")
    return jobs.enqueue(ctx.conn, kind=kind, user=ctx.user, profile_id=ctx.profile["id"], params=params)


@router.get("/jobs")
def jobs_list(active: bool = False, ctx: Ctx = Depends(auth)):
    return jobs.list_jobs(ctx.conn, active_only=active)


@router.get("/jobs/{job_id}")
def jobs_get(job_id: int, ctx: Ctx = Depends(auth)):
    job = jobs.get_job(ctx.conn, job_id)
    if job is None:
        raise LookupError("job not found")
    return job


@router.post("/jobs/{job_id}/continue")
def jobs_continue(job_id: int, ctx: Ctx = Depends(auth)):
    return jobs.continue_job(ctx.conn, job_id, ctx.user)


@router.post("/jobs/{job_id}/cancel")
def jobs_cancel(job_id: int, ctx: Ctx = Depends(auth)):
    return jobs.cancel_job(ctx.conn, job_id, ctx.user)


@router.get("/schedules")
def schedules_list(ctx: Ctx = Depends(auth)):
    return jobs.list_schedules(ctx.conn)


@router.post("/schedules")
def schedules_create(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return jobs.create_schedule(ctx.conn, user=ctx.user, name=data.get("name", ""), kind=data.get("kind", "collect"),
                                interval_minutes=data.get("interval_minutes", 60), profile_id=ctx.profile["id"])


@router.put("/schedules/{schedule_id}")
def schedules_update(schedule_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return jobs.update_schedule(ctx.conn, user=ctx.user, schedule_id=schedule_id, enabled=data.get("enabled"),
                                interval_minutes=data.get("interval_minutes"))


@router.delete("/schedules/{schedule_id}")
def schedules_delete(schedule_id: int, ctx: Ctx = Depends(auth)):
    jobs.delete_schedule(ctx.conn, user=ctx.user, schedule_id=schedule_id)
    return {"ok": True}


# ------------------------------------------------------------------ items, translation, entities, copies


@router.get("/items")
def items_list(kind: str | None = None, view: str | None = None, q: str | None = None, source_id: int | None = None,
               limit: int = 100, offset: int = 0, ctx: Ctx = Depends(auth)):
    return items_mod.list_items(ctx.conn, kind=kind, view=view, q=q, source_id=source_id, limit=limit, offset=offset)


@router.get("/items/{item_id}")
def items_get(item_id: int, ctx: Ctx = Depends(auth)):
    return items_mod.get_item(ctx.conn, item_id)


@router.patch("/items/{item_id}")
def items_patch(item_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    return items_mod.update_item(ctx.conn, user=ctx.user, item_id=item_id, changes=body(payload))


@router.put("/items/{item_id}/translation")
def items_translation(item_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    return translate_mod.set_translation(ctx.conn, item_id=item_id, text=body(payload).get("text", ""), user=ctx.user)


@router.post("/translation/retry")
def translation_retry(ctx: Ctx = Depends(auth)):
    return {"queued": translate_mod.retry_failed(ctx.conn, ctx.user)}


@router.post("/items/{item_id}/entities")
def entities_add(item_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return entities_mod.add_entity(ctx.conn, item_id=item_id, name=data.get("name", ""), etype=data.get("type", "other"),
                                   user=ctx.user)


@router.delete("/items/{item_id}/entities/{entity_id}")
def entities_remove(item_id: int, entity_id: int, ctx: Ctx = Depends(auth)):
    entities_mod.remove_entity(ctx.conn, item_id=item_id, entity_id=entity_id, user=ctx.user)
    return {"ok": True}


@router.post("/items/{item_id}/entities/done")
def entities_done(item_id: int, ctx: Ctx = Depends(auth)):
    entities_mod.mark_done(ctx.conn, item_id=item_id, user=ctx.user)
    return {"ok": True}


@router.post("/entities/retry")
def entities_retry(ctx: Ctx = Depends(auth)):
    return {"queued": entities_mod.retry_failed(ctx.conn, ctx.user)}


@router.get("/duplicates")
def duplicates_list(status: str = "suggested", ctx: Ctx = Depends(auth)):
    return dedup.suggestions(ctx.conn, status=status)


@router.post("/duplicates/decide")
def duplicates_decide(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    dedup.decide_near_duplicate(ctx.conn, item_id=int(data["item_id"]), original_id=int(data["original_id"]),
                                confirm=bool(data.get("confirm")), user=ctx.user)
    return {"ok": True}


@router.post("/duplicates/mark")
def duplicates_mark(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    dedup.mark_duplicate(ctx.conn, item_id=int(data["item_id"]), original_id=int(data["original_id"]), user=ctx.user)
    return {"ok": True}


# ------------------------------------------------------------------ events and social posts


@router.get("/events")
def events_list(status: str = "open", min_articles: int = 1, needs_review: bool | None = None, q: str | None = None,
                limit: int = 100, offset: int = 0, ctx: Ctx = Depends(auth)):
    return events.list_events(ctx.conn, status=status, min_articles=min_articles, needs_review=needs_review, q=q,
                              limit=limit, offset=offset)


@router.post("/events")
def events_create(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return events.create_event(ctx.conn, user=ctx.user, item_ids=[int(i) for i in data.get("item_ids", [])],
                               title=data.get("title"))


@router.get("/events/{event_id}")
def events_get(event_id: int, ctx: Ctx = Depends(auth)):
    return events.get_event(ctx.conn, event_id)


@router.patch("/events/{event_id}")
def events_patch(event_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return events.update_event(ctx.conn, user=ctx.user, event_id=event_id, title=data.get("title"),
                               topic=data.get("topic"), review_status=data.get("review_status"),
                               archived=data.get("archived"))


@router.post("/events/{event_id}/items")
def events_add_items(event_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    return events.add_items(ctx.conn, user=ctx.user, event_id=event_id,
                            item_ids=[int(i) for i in body(payload).get("item_ids", [])])


@router.post("/events/{event_id}/items/{item_id}/decision")
def events_decide(event_id: int, item_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    events.decide_item(ctx.conn, user=ctx.user, event_id=event_id, item_id=item_id,
                       accept=bool(body(payload).get("accept")))
    return events.get_event(ctx.conn, event_id)


@router.post("/events/{event_id}/accept-all")
def events_accept_all(event_id: int, ctx: Ctx = Depends(auth)):
    events.accept_all_candidates(ctx.conn, user=ctx.user, event_id=event_id)
    return events.get_event(ctx.conn, event_id)


@router.post("/events/{event_id}/merge")
def events_merge(event_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    return events.merge_events(ctx.conn, user=ctx.user, target_id=event_id,
                               source_id=int(body(payload).get("other_id", 0)))


@router.post("/events/{event_id}/split")
def events_split(event_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return events.split_event(ctx.conn, user=ctx.user, event_id=event_id,
                              item_ids=[int(i) for i in data.get("item_ids", [])], title=data.get("title"))


@router.post("/events/{event_id}/social/{item_id}/decision")
def social_decide(event_id: int, item_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    social_rank.decide_post(ctx.conn, user=ctx.user, event_id=event_id, item_id=item_id,
                            accept=bool(body(payload).get("accept")))
    return events.get_event(ctx.conn, event_id)


@router.post("/events/{event_id}/social")
def social_attach(event_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    social_rank.attach_post(ctx.conn, user=ctx.user, event_id=event_id, item_id=int(body(payload).get("item_id", 0)))
    return events.get_event(ctx.conn, event_id)


@router.get("/unassigned")
def unassigned(limit: int = 300, ctx: Ctx = Depends(auth)):
    return events.unassigned(ctx.conn, limit=limit)


# ------------------------------------------------------------------ tuning (M7)


@router.get("/tuning")
def tuning_list(ctx: Ctx = Depends(auth)):
    return tuning.list_sets(ctx.conn)


@router.post("/tuning")
def tuning_create(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return tuning.create_set(ctx.conn, user=ctx.user, name=data.get("name", ""), size=int(data.get("size", 60)))


@router.get("/tuning/{set_id}")
def tuning_get(set_id: int, ctx: Ctx = Depends(auth)):
    return tuning.get_set(ctx.conn, set_id)


@router.put("/tuning/{set_id}/labels/{item_id}")
def tuning_label(set_id: int, item_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    tuning.set_label(ctx.conn, user=ctx.user, set_id=set_id, item_id=item_id, label=body(payload).get("label", ""))
    return {"ok": True}


@router.delete("/tuning/{set_id}")
def tuning_delete(set_id: int, ctx: Ctx = Depends(auth)):
    tuning.delete_set(ctx.conn, user=ctx.user, set_id=set_id)
    return {"ok": True}


@router.post("/tuning/apply")
def tuning_apply(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return tuning.apply_threshold(ctx.conn, user=ctx.user, profile_id=int(data.get("profile_id", 0)),
                                  method=data.get("method", ""), value=float(data.get("value", 0)))


# ------------------------------------------------------------------ stories (Stage 5)


@router.get("/stories")
def stories_list(everyone: bool = False, ctx: Ctx = Depends(auth)):
    return stories.list_stories(ctx.conn, ctx.user, everyone=everyone)


@router.post("/stories")
def stories_create(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return stories.create_story(ctx.conn, user=ctx.user, event_id=int(data.get("event_id", 0)), profile=ctx.profile,
                                title=data.get("title"))


@router.get("/stories/{story_id}")
def stories_get(story_id: int, ctx: Ctx = Depends(auth)):
    return stories.get_story(ctx.conn, story_id, ctx.user)


@router.patch("/stories/{story_id}")
def stories_patch(story_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return stories.update_story(ctx.conn, user=ctx.user, story_id=story_id, title=data.get("title"),
                                angle_notes=data.get("angle_notes"), angle_input=data.get("angle_input"))


@router.post("/stories/{story_id}/citations")
def citations_add(story_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    stories.add_citation(ctx.conn, user=ctx.user, story_id=story_id, item_id=int(data.get("item_id", 0)),
                         label=data.get("label"), note=data.get("note", ""))
    return stories.get_story(ctx.conn, story_id, ctx.user)


@router.patch("/stories/{story_id}/citations/{citation_id}")
def citations_update(story_id: int, citation_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    stories.update_citation(ctx.conn, user=ctx.user, story_id=story_id, citation_id=citation_id,
                            label=data.get("label"), note=data.get("note"))
    return stories.get_story(ctx.conn, story_id, ctx.user)


@router.delete("/stories/{story_id}/citations/{citation_id}")
def citations_remove(story_id: int, citation_id: int, ctx: Ctx = Depends(auth)):
    stories.remove_citation(ctx.conn, user=ctx.user, story_id=story_id, citation_id=citation_id)
    return stories.get_story(ctx.conn, story_id, ctx.user)


@router.post("/stories/{story_id}/versions")
def versions_save(story_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    stories.save_version(ctx.conn, user=ctx.user, story_id=story_id, body=data.get("body", ""),
                         note=data.get("note", ""), working_language=ctx.profile["settings"]["working_language"])
    return stories.get_story(ctx.conn, story_id, ctx.user)


@router.get("/stories/{story_id}/versions/{version_no}")
def versions_get(story_id: int, version_no: int, ctx: Ctx = Depends(auth)):
    stories.get_story(ctx.conn, story_id, ctx.user)
    row = one(ctx.conn, "SELECT * FROM story_versions WHERE story_id = ? AND version_no = ?", (story_id, version_no))
    if row is None:
        raise LookupError("version not found")
    return row


@router.post("/stories/{story_id}/versions/{version_id}/restore")
def versions_restore(story_id: int, version_id: int, ctx: Ctx = Depends(auth)):
    stories.restore_version(ctx.conn, user=ctx.user, story_id=story_id, version_id=version_id,
                            working_language=ctx.profile["settings"]["working_language"])
    return stories.get_story(ctx.conn, story_id, ctx.user)


@router.get("/stories/{story_id}/compare")
def versions_compare(story_id: int, a: int = Query(...), b: int = Query(...), ctx: Ctx = Depends(auth)):
    return stories.compare_versions(ctx.conn, user=ctx.user, story_id=story_id, a=a, b=b)


@router.post("/stories/{story_id}/check")
def stories_check(story_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    return stories.run_check(ctx.conn, user=ctx.user, story_id=story_id, body=body(payload).get("body"),
                             working_language=ctx.profile["settings"]["working_language"])


@router.post("/stories/{story_id}/mark-checked")
def stories_mark_checked(story_id: int, ctx: Ctx = Depends(auth)):
    return stories.mark_checked(ctx.conn, user=ctx.user, story_id=story_id,
                                working_language=ctx.profile["settings"]["working_language"])


@router.get("/stories/{story_id}/export")
def stories_export(story_id: int, format: str = "md", ctx: Ctx = Depends(auth)):
    filename, media, content = stories.export_story(ctx.conn, user=ctx.user, story_id=story_id, fmt=format)
    return PlainTextResponse(content, media_type=f"{media}; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# ------------------------------------------------------------------ audit record and backups


@router.get("/audit")
def audit_list(stage: str | None = None, target_type: str | None = None, target_id: str | None = None,
               user_id: int | None = None, limit: int = 100, before_id: int | None = None, ctx: Ctx = Depends(auth)):
    return audit.query(ctx.conn, stage=stage, target_type=target_type, target_id=target_id, user_id=user_id,
                       limit=limit, before_id=before_id)


@router.get("/audit/verify")
def audit_verify(ctx: Ctx = Depends(auth)):
    return audit.verify_chain(ctx.conn)


@router.get("/backups")
def backups_list(ctx: Ctx = Depends(admin)):
    return list_backups(ctx.conn, ctx.config.backup_dir)


@router.post("/backups")
def backups_create(ctx: Ctx = Depends(admin)):
    return backup_now(ctx.conn, ctx.config.backup_dir, trigger="manual", user=ctx.user)


# ------------------------------------------------------------------ readers: files, folders, article pages

MAX_UPLOAD_BYTES = 4 * 1024 ** 3


@router.post("/files")
async def files_upload(request: Request, name: str = Query(...), item_id: int | None = None, ctx: Ctx = Depends(auth)):
    """Receive one file as the raw request body. It waits in the inbox until it has been read, then is deleted."""
    profile = ctx.profile
    file_name = Path(name).name.strip()
    if not file_name:
        raise ValueError("The file needs a name.")
    ext = Path(file_name).suffix.lower().lstrip(".")
    reading.reader_or_error(profile, ext)
    inbox = ctx.config.data_dir / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    target = inbox / f"{uuid.uuid4().hex}.{ext}"
    digest, size = hashlib.sha256(), 0
    try:
        with open(target, "wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise ValueError("Files larger than 4 GB cannot be uploaded. Add the folder that holds it instead.")
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            raise ValueError("The file is empty.")
        result = reading.add_file(ctx.conn, user=ctx.user, profile=profile, path=target, origin="upload",
                                  file_name=file_name, sha256=digest.hexdigest(), size=size, item_id=item_id)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    if result["duplicate"]:
        target.unlink(missing_ok=True)
    return result


@router.post("/files/folder")
def files_folder(payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return reading.add_folder(ctx.conn, user=ctx.user, profile=ctx.profile, folder=str(data.get("path") or ""),
                              recursive=bool(data.get("recursive", True)))


@router.get("/readings")
def readings_list(status: str | None = None, item_id: int | None = None, limit: int = 100, offset: int = 0,
                  ctx: Ctx = Depends(auth)):
    return reading.list_readings(ctx.conn, status=status, item_id=item_id, limit=limit, offset=offset)


@router.get("/readings/{reading_id}")
def readings_get(reading_id: int, ctx: Ctx = Depends(auth)):
    return reading.get_reading(ctx.conn, reading_id)


def _kept_file(ctx: Ctx, reading_id: int) -> tuple[dict, Path]:
    found = reading.get_reading(ctx.conn, reading_id)
    path = Path(found["file_path"]) if found["file_path"] else None
    if path is None or not path.exists():
        raise LookupError("The file is not kept (only what was read is stored), or it has been moved.")
    return found, path


@router.get("/readings/{reading_id}/preview")
def readings_preview(reading_id: int, ctx: Ctx = Depends(auth)):
    """Pictures as a JPEG (so HEIC shows in every browser); videos and audio as they are."""
    found, path = _kept_file(ctx, reading_id)
    if found["reader"] == "picture":
        from ..readers.picture import open_picture, to_jpeg

        return RawResponse(to_jpeg(open_picture(path), max_side=1600), media_type="image/jpeg",
                           headers={"Cache-Control": "no-store"})
    if found["reader"] == "video":
        media = mimetypes.guess_type(found["file_name"] or "")[0] or "application/octet-stream"
        return FileResponse(path, media_type=media, headers={"Cache-Control": "no-store"})
    raise ValueError("Documents are not shown in the browser; open the original file instead.")


@router.put("/readings/{reading_id}")
def readings_write(reading_id: int, payload: dict | None = Body(None), ctx: Ctx = Depends(auth)):
    data = body(payload)
    return reading.write_reading(ctx.conn, user=ctx.user, reading_id=reading_id, text=data.get("text", ""),
                                 title=data.get("title"))


@router.post("/readings/{reading_id}/retry")
def readings_retry(reading_id: int, ctx: Ctx = Depends(auth)):
    return reading.retry_reading(ctx.conn, user=ctx.user, reading_id=reading_id)


@router.delete("/readings/{reading_id}")
def readings_remove(reading_id: int, ctx: Ctx = Depends(auth)):
    reading.remove_reading(ctx.conn, user=ctx.user, reading_id=reading_id)
    return {"ok": True}


@router.post("/items/{item_id}/read-article")
def items_read_article(item_id: int, ctx: Ctx = Depends(auth)):
    return reading.read_article_page(ctx.conn, user=ctx.user, profile=ctx.profile, item_id=item_id)
