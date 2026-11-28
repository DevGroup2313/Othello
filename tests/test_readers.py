"""Text, picture and video readers in the processing stage."""

import io
import json
from pathlib import Path

import av
import httpx
import numpy as np
import pytest
from PIL import Image

from othello import audit
from othello.models import ChatResult, ModelBlocked
from othello.models.transcribe import Transcriber, TranscriptResult
from othello.netguard import make_client
from othello.reading import (add_file, add_folder, excerpt, get_reading, list_readings, read_article_page,
                             remove_reading, retry_reading, run_reading, sha256_file, write_reading)
from othello.readers.text import read_docx, read_html, read_pdf, read_plain
from othello.readers.video import probe
from othello.settings import set_app_setting

from .fakes import FakeProvider
from .test_processing import with_settings


# ------------------------------------------------------------------ sample files

def tiny_pdf(text: str) -> bytes:
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
            " /Resources << /Font << /F1 5 0 R >> >> >>"]
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET"
    objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n{body}\nendobj\n".encode())
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def make_picture(path: Path, taken: str | None = "2026:11:27 08:30:00") -> Path:
    img = Image.new("RGB", (2400, 1600), (30, 90, 160))
    exif = Image.Exif()
    if taken:
        exif.get_ifd(0x8769)[36867] = taken
    img.save(path, format="JPEG", exif=exif)
    return path


def make_video(path: Path, seconds: int = 3, *, sound: bool = True) -> Path:
    with av.open(str(path), "w") as out:
        v = out.add_stream("mpeg4", rate=10)
        v.width, v.height, v.pix_fmt = 160, 120, "yuv420p"
        a = out.add_stream("aac", rate=16000) if sound else None
        for i in range(seconds * 10):
            img = np.zeros((120, 160, 3), dtype=np.uint8)
            img[:, :, i % 3] = 200
            for packet in v.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                out.mux(packet)
        for packet in v.encode():
            out.mux(packet)
        if a is None:
            return path
        t = np.arange(16000 * seconds) / 16000.0
        samples = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        for start in range(0, len(samples), 1024):
            frame = av.AudioFrame.from_ndarray(samples[start:start + 1024].reshape(1, -1), format="fltp", layout="mono")
            frame.sample_rate = 16000
            for packet in a.encode(frame):
                out.mux(packet)
        for packet in a.encode():
            out.mux(packet)
    return path


# ------------------------------------------------------------------ fake models

class FakeVision(FakeProvider):
    def vision(self, *, model, prompt, images, max_tokens=None):
        self.calls.append({"vision": len(images), "prompt": prompt, "sizes": [Image.open(io.BytesIO(i)).size for i in images]})
        return ChatResult(text="Flood water covers a harbour street. A sign reads PORTSMOUTH QUAY.", model="fake-vl")


class FakeSpeech(Transcriber):
    name, is_local = "whisper_local", True

    def __init__(self):
        self.calls = []

    def transcribe(self, path, *, language=None):
        self.calls.append(path)
        return TranscriptResult(text="The water rose fast at Portsmouth quay. Three hundred homes were hit and 40 people were moved.",
                                segments=[{"start": 0.0, "end": 1.4, "text": "The water rose fast at Portsmouth quay."},
                                          {"start": 1.4, "end": 2.9, "text": "Three hundred homes were hit and 40 people were moved."}],
                                language="en", duration=3.0, model="small", model_version="faster-whisper small")


def factories(vision=None, speech=None):
    vision = vision or FakeVision()
    speech = speech or FakeSpeech()
    return {"factory": lambda conn, name: vision, "transcriber_factory": lambda conn, name, model: speech}, vision, speech


def add(db, admin, profile, path: Path, *, origin="upload", item_id=None):
    sha, size = sha256_file(path)
    return add_file(db, user=admin, profile=profile, path=path, origin=origin, file_name=path.name, sha256=sha,
                    size=size, item_id=item_id)


# ------------------------------------------------------------------ text reader

def test_text_reader_formats(tmp_path):
    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(tiny_pdf("Storm floods Portsmouth harbour"))
    assert read_pdf(pdf).text == "Storm floods Portsmouth harbour"
    import docx
    document = docx.Document()
    document.core_properties.title = "Council statement"
    document.add_paragraph("The council opened two shelters on Friday.")
    word = tmp_path / "statement.docx"
    document.save(word)
    result = read_docx(word)
    assert result.title == "Council statement" and "two shelters" in result.text
    html = ("<html><head><title>Harbour flood</title></head><body><nav>Home News Sport</nav><article><h1>Harbour flood"
            "</h1><p>The storm flooded Portsmouth harbour on Friday morning, officials said, and about 300 homes were "
            "affected.</p><p>Residents were moved to two shelters as the river burst its banks.</p></article>"
            "<footer>Copyright</footer></body></html>")
    page = read_html(html)
    assert "300 homes" in page.text and "Home News Sport" not in page.text and page.title == "Harbour flood"
    latin = tmp_path / "notes.txt"
    latin.write_bytes("Caf\xe9 owners describe the flood".encode("cp1252"))
    assert read_plain(latin).text.startswith("Café owners")


def test_text_files_are_read_in_any_mode_and_uploads_are_deleted(db, admin, profile, tmp_path):
    manual = with_settings(profile, {"modes": {"reading": "manual"}})
    upload = tmp_path / "inbox-copy.pdf"
    upload.write_bytes(tiny_pdf("Storm floods Portsmouth harbour"))
    reading = add(db, admin, manual, upload)
    stats = run_reading(db, profile=manual, user=admin)
    assert stats["read"] == 1 and stats["waiting_for_person"] == 0
    done = get_reading(db, reading["id"])
    assert done["status"] == "done" and done["method"] == "pdf text" and done["file_path"] is None
    assert not upload.exists()  # only what was read is kept
    item = db.execute("SELECT kind, headline, url, translation_status FROM items WHERE id = ?", (done["item_id"],)).fetchone()
    assert item["kind"] == "document" and item["headline"] == "Storm floods Portsmouth harbour"
    assert item["url"].startswith("file:sha256:")
    assert [r["action"] for r in audit.query(db, stage="processing")][:2] == ["reading_run", "file_read"]


def test_types_are_chosen_per_profile(db, admin, profile, tmp_path):
    exe = tmp_path / "tool.exe"
    exe.write_bytes(b"x")
    with pytest.raises(ValueError, match="no reader"):
        add(db, admin, profile, exe)
    gif = tmp_path / "anim.gif"
    Image.new("RGB", (10, 10)).save(gif)
    with pytest.raises(ValueError, match="not chosen"):
        add(db, admin, profile, gif)  # gif is readable but not ticked by default
    no_pictures = with_settings(profile, {"readers": {"picture": {"enabled": False}}})
    with pytest.raises(ValueError, match="turned off"):
        add(db, admin, no_pictures, make_picture(tmp_path / "p.jpg"))


def test_duplicates_and_folders(db, admin, profile, tmp_path):
    folder = tmp_path / "evidence"
    (folder / "sub").mkdir(parents=True)
    (folder / ".hidden").mkdir()
    (folder / "a.txt").write_text("Shelters opened in Portsmouth.")
    (folder / "sub" / "b.md").write_text("# Second note\nThe quay was closed.")
    (folder / ".hidden" / "c.txt").write_text("hidden")
    (folder / "d.exe").write_bytes(b"x")
    stats = add_folder(db, user=admin, profile=profile, folder=str(folder))
    assert stats["found"] == 2 and stats["added"] == 2
    again = add_folder(db, user=admin, profile=profile, folder=str(folder))
    assert again["already_added"] == 2 and again["added"] == 0
    run_reading(db, profile=profile, user=admin)
    assert (folder / "a.txt").exists()  # folder files are read where they are, never deleted
    titles = sorted(r["title"] for r in list_readings(db)["readings"])
    assert titles == ["Second note", "Shelters opened in Portsmouth."]
    with pytest.raises(ValueError, match="not found"):
        add_folder(db, user=admin, profile=profile, folder=str(tmp_path / "missing"))


# ------------------------------------------------------------------ picture reader

def test_picture_reader_describes_and_dates(db, admin, profile, tmp_path):
    kw, vision, _ = factories()
    reading = add(db, admin, profile, make_picture(tmp_path / "IMG_0042.jpg"))
    stats = run_reading(db, profile=profile, user=admin, **kw)
    assert stats["read"] == 1
    done = get_reading(db, reading["id"])
    assert done["text"].startswith("Flood water covers a harbour street") and done["method"] == "vision:builtin/qwen3-vl-4b"
    assert done["details"]["width"] == 2400
    assert max(vision.calls[0]["sizes"][0]) == 1280  # pictures are shrunk before they are sent
    item = db.execute("SELECT headline, published_at, published_at_approx FROM items WHERE id = ?",
                      (done["item_id"],)).fetchone()
    assert item["headline"] == "Flood water covers a harbour street."
    assert item["published_at"] == "2026-11-27T08:30:00Z" and item["published_at_approx"] == 0
    call = db.execute("SELECT task, prompt_text FROM model_calls").fetchone()
    assert call["task"] == "vision" and "not stored" in call["prompt_text"]


def test_manual_mode_waits_for_a_person(db, admin, profile, tmp_path):
    manual = with_settings(profile, {"modes": {"reading": "manual"}})
    upload = make_picture(tmp_path / "scene.jpg")
    reading = add(db, admin, manual, upload)
    stats = run_reading(db, profile=manual, user=admin)
    assert stats["waiting_for_person"] == 1
    waiting = get_reading(db, reading["id"])
    assert waiting["status"] == "waiting" and waiting["details"]["taken_at"] == "2026-11-27T08:30:00Z"
    assert upload.exists()  # kept until a person has described it
    written = write_reading(db, user=admin, reading_id=reading["id"], text="Sandbags outside a shop. A sign: QUAY STREET.")
    assert written["status"] == "done" and written["method"] == "manual" and not upload.exists()
    assert audit.query(db, stage="processing")[0]["action"] == "reading_written"


# ------------------------------------------------------------------ video reader

def test_video_reader_transcribes_and_describes_frames(db, admin, profile, tmp_path):
    kw, vision, speech = factories()
    video = make_video(tmp_path / "clip.mp4")
    assert probe(video)["has_audio"]
    reading = add(db, admin, profile, video)
    run_reading(db, profile=profile, user=admin, **kw)
    done = get_reading(db, reading["id"])
    assert done["status"] == "done", done["error"]
    assert "Transcript:\n[00:00] The water rose fast at Portsmouth quay." in done["text"]
    assert "What the video shows:" in done["text"] and done["details"]["frames_described"] == 3
    assert done["method"] == "speech:whisper_local/small + vision:builtin/qwen3-vl-4b"
    assert done["language"] == "en" and speech.calls
    tasks = [r[0] for r in db.execute("SELECT task FROM model_calls ORDER BY id")]
    assert tasks == ["transcribe", "vision", "vision", "vision"]


def test_video_for_a_social_post_fills_its_transcript(db, admin, profile, tmp_path):
    from othello.collect import import_items
    post = import_items(db, kind="social", user=admin, rows=[{"platform": "tiktok", "post_url": "https://www.tiktok.com/@a/video/1",
                                                              "caption": "Look at this", "posted_at": "2026-11-27T09:00:00Z"}])["new_ids"][0]
    kw, _, _ = factories()
    add(db, admin, profile, make_video(tmp_path / "tiktok.mp4"), item_id=post)
    run_reading(db, profile=profile, user=admin, **kw)
    transcript = db.execute("SELECT transcript FROM items WHERE id = ?", (post,)).fetchone()[0]
    assert transcript.startswith("The water rose fast at Portsmouth quay.")


def test_video_limits_and_blocked_models(db, admin, profile, tmp_path):
    short = with_settings(profile, {"readers": {"video": {"max_minutes": 1}}})
    long_video = make_video(tmp_path / "long.mp4", seconds=3)
    reading = add(db, admin, short, long_video)
    kw, _, _ = factories()
    import othello.readers.video as video_mod
    real_probe = video_mod.probe
    video_mod.probe = lambda path: {**real_probe(path), "duration": 4000.0}
    try:
        run_reading(db, profile=short, user=admin, **kw)
    finally:
        video_mod.probe = real_probe
    failed = get_reading(db, reading["id"])
    assert failed["status"] == "failed" and "limit of 1 minutes" in failed["error"]
    retry_reading(db, user=admin, reading_id=reading["id"])

    class Blocked(Transcriber):
        is_local = True

        def transcribe(self, path, *, language=None):
            raise ModelBlocked("Offline mode is on")

    stats = run_reading(db, profile=profile, user=admin, factory=lambda c, n: FakeVision(),
                        transcriber_factory=lambda c, n, m: Blocked())
    assert stats["errors"] == ["Offline mode is on"] and get_reading(db, reading["id"])["status"] == "pending"
    remove_reading(db, user=admin, reading_id=reading["id"])
    assert get_reading(db, reading["id"])["status"] == "skipped" and not long_video.exists()


# ------------------------------------------------------------------ article pages, excerpts, drafting

ARTICLE_HTML = ("<html><head><title>Harbour flood</title></head><body><article><h1>Harbour flood</h1><p>"
                + "The storm flooded Portsmouth harbour on Friday morning, officials said. " * 3
                + "About 300 homes were affected and two shelters opened.</p></article></body></html>")


def test_article_pages_only_on_request(db, admin, profile):
    from .test_processing import add_items
    item = add_items(db, [{"headline": "Storm floods harbour", "domain": "news.example"}])[0]
    with pytest.raises(ValueError, match="turned off"):
        read_article_page(db, user=admin, profile=profile, item_id=item)
    allowed = with_settings(profile, {"readers": {"text": {"article_pages": "on_request"}}})

    def factory(*, offline, timeout=30.0):
        return make_client(offline=offline, transport=httpx.MockTransport(
            lambda r: httpx.Response(200, text=ARTICLE_HTML, headers={"content-type": "text/html"})))

    reading = read_article_page(db, user=admin, profile=allowed, item_id=item, client_factory=factory)
    assert reading["status"] == "done" and reading["origin"] == "article_page" and "300 homes" in reading["text"]
    set_app_setting(db, "offline_mode", True, admin)
    with pytest.raises(ValueError, match="Offline"):
        read_article_page(db, user=admin, profile=allowed, item_id=item, client_factory=factory)


def test_excerpt_picks_related_sentences():
    text = ("The council met on Monday to discuss parking. " * 5 + "Flood water reached 2 metres at Portsmouth quay. "
            + "The weather was mild in other towns. " * 5 + "Officials said 300 homes were flooded.")
    short = excerpt(text, {"flood", "portsmouth", "homes", "flooded"}, max_chars=160)
    assert "2 metres" in short and "300 homes" in short and "parking" not in short


def test_drafts_see_excerpts_and_the_check_uses_them(db, admin, profile, tmp_path):
    from othello.events import create_event
    from othello.social_rank import attach_post
    from othello.stories import add_citation, create_story, generate_draft, run_check
    from .test_events_social import ARTICLES, load_articles
    ids = load_articles(db, admin, ARTICLES[:2])
    kw, _, _ = factories()
    reading = add(db, admin, profile, make_video(tmp_path / "quay.mp4"))
    run_reading(db, profile=profile, user=admin, **kw)
    doc_item = get_reading(db, reading["id"])["item_id"]
    event = create_event(db, user=admin, item_ids=ids, title="Portsmouth harbour flood")
    attach_post(db, user=admin, event_id=event["id"], item_id=doc_item)
    story = create_story(db, user=admin, event_id=event["id"], profile=profile)
    add_citation(db, user=admin, story_id=story["id"], item_id=ids[0])
    cite = add_citation(db, user=admin, story_id=story["id"], item_id=doc_item)
    assert cite["label"] == "single_source"
    fake = FakeProvider(lambda call: "Flood at the quay\nThree hundred homes were hit, a resident said [2]. "
                                     "The storm flooded the harbour [1].")
    generate_draft(db, user=admin, story_id=story["id"], profile=profile, factory=lambda c, n: fake)
    prompt = fake.calls[0]["user"]
    assert "Source: a file a person added (quay.mp4)" in prompt
    assert "What was read from it (excerpt, may be partial):" in prompt and "Three hundred homes" in prompt
    # The check compares numbers with everything read from the file, not only the excerpt.
    check = run_check(db, user=admin, story_id=story["id"], body="About 40 people were moved [2]. Then 75 people left [2].")
    flagged = [w["text"] for w in check["warnings"] if w["type"] == "unsupported_number"]
    assert len(flagged) == 1 and "75" in flagged[0]


def test_files_are_ranked_against_events(db, admin, profile, tmp_path):
    from othello.clustering import run_clustering
    from othello.social_rank import run_social_ranking
    from .test_events_social import ARTICLES, load_articles, tfidf_profile
    load_articles(db, admin, ARTICLES[:3])
    run_clustering(db, profile=tfidf_profile(profile), user=admin)
    note = tmp_path / "quay-note.txt"
    note.write_text("Portsmouth harbour flooded after the storm. Evacuation of streets near the quay.")
    reading = add(db, admin, profile, note)
    run_reading(db, profile=profile, user=admin)
    db.execute("UPDATE items SET published_at = '2026-11-27T09:30:00Z' WHERE id = ?",
               (get_reading(db, reading["id"])["item_id"],))
    stats = run_social_ranking(db, profile=profile, user=admin)
    assert stats["new_candidates"] >= 1
    kinds = {r[0] for r in db.execute("SELECT i.kind FROM social_candidates sc JOIN items i ON i.id = sc.item_id")}
    assert kinds == {"document"}


# ------------------------------------------------------------------ the API

@pytest.fixture
def web(tmp_path):
    from fastapi.testclient import TestClient

    from othello.config import Config
    from othello.web.app import create_app

    from .fakes import factory_for
    from .test_web import sign_up
    vision = FakeVision()
    app = create_app(Config(data_dir=tmp_path / "data"), start_worker=False, factory=factory_for(vision))
    client = TestClient(app)
    return client, app, sign_up(client), vision


def test_upload_preview_and_read_through_the_api(web, tmp_path):
    from othello.jobs import run_pending
    client, app, headers, vision = web
    data = make_picture(tmp_path / "harbour.jpg").read_bytes()
    raw = {**headers, "content-type": "application/octet-stream"}
    r = client.post("/api/files", params={"name": "harbour.jpg"}, content=data, headers=raw)
    assert r.status_code == 200, r.text
    reading = r.json()
    inbox = app.state.config.data_dir / "inbox"
    assert len(list(inbox.iterdir())) == 1
    again = client.post("/api/files", params={"name": "copy.jpg"}, content=data, headers=raw).json()
    assert again["duplicate"] and len(list(inbox.iterdir())) == 1  # a second copy is not kept
    preview = client.get(f"/api/readings/{reading['id']}/preview")
    assert preview.headers["content-type"] == "image/jpeg"
    assert max(Image.open(io.BytesIO(preview.content)).size) == 1600
    refused = client.post("/api/files", params={"name": "tool.exe"}, content=b"x", headers=raw)
    assert refused.status_code == 400 and "no reader" in refused.json()["detail"]
    assert client.post("/api/files", params={"name": "empty.jpg"}, content=b"", headers=raw).status_code == 400
    assert client.post("/api/files", params={"name": "a.jpg"}, content=data).status_code == 403  # needs the token
    assert len(list(inbox.iterdir())) == 1  # refused uploads leave nothing behind
    job = client.post("/api/jobs", json={"kind": "stage", "stage": "reading"}, headers=headers).json()
    run_pending(app.state.database, factory=app.state.factory)
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "done"
    done = client.get(f"/api/readings/{reading['id']}").json()
    assert done["status"] == "done" and done["text"].startswith("Flood water") and not done["file_kept"]
    assert not list(inbox.iterdir())  # the picture itself is gone once it has been read
    assert client.get(f"/api/readings/{reading['id']}/preview").status_code == 404
    listing = client.get("/api/readings").json()
    assert listing["total"] == 1 and listing["readings"][0]["excerpt"].startswith("Flood water")
    document = client.get("/api/items", params={"kind": "document"}).json()["items"][0]
    assert document["readings_done"] == 1 and document["readings_open"] == 0


def test_folders_text_previews_and_article_pages_through_the_api(web, tmp_path):
    client, app, headers, _ = web
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "a.txt").write_text("Shelters opened near the quay.")
    r = client.post("/api/files/folder", json={"path": str(folder)}, headers=headers)
    assert r.status_code == 200 and r.json()["added"] == 1
    first = client.get("/api/readings").json()["readings"][0]
    assert first["file_kept"] and first["origin"] == "folder"
    blocked = client.get(f"/api/readings/{first['id']}/preview")
    assert blocked.status_code == 400  # documents are never shown inside the page
    written = client.put(f"/api/readings/{first['id']}", json={"text": "Corrected text."}, headers=headers).json()
    assert written["text"] == "Corrected text." and written["method"] == "manual"
    assert client.delete(f"/api/readings/{first['id']}", headers=headers).json()["ok"]
    assert (folder / "a.txt").exists()  # removing a reading never deletes a file in the person's folder
    assert client.post("/api/files/folder", json={"path": str(tmp_path / "nope")}, headers=headers).status_code == 400
    from .test_web import CSV
    client.post("/api/import/article", json={"csv": CSV}, headers=headers)
    article = client.get("/api/items", params={"kind": "article"}).json()["items"][0]
    page = client.post(f"/api/items/{article['id']}/read-article", headers=headers)
    assert page.status_code == 400 and "turned off" in page.json()["detail"]


def test_reading_again_follows_where_the_file_is(db, admin, profile, tmp_path):
    folder = tmp_path / "kept"
    folder.mkdir()
    (folder / "note.txt").write_text("First version of the note.")
    add_folder(db, user=admin, profile=profile, folder=str(folder))
    run_reading(db, profile=profile, user=admin)
    reading = list_readings(db)["readings"][0]
    assert reading["status"] == "done"
    (folder / "note.txt").write_text("Second version of the note.")
    retry_reading(db, user=admin, reading_id=reading["id"])  # a file read in place can be read again
    with pytest.raises(ValueError, match="already waiting"):
        retry_reading(db, user=admin, reading_id=reading["id"])
    run_reading(db, profile=profile, user=admin)
    assert get_reading(db, reading["id"])["text"] == "Second version of the note."
    (folder / "note.txt").unlink()
    with pytest.raises(ValueError, match="no longer where it was added"):
        retry_reading(db, user=admin, reading_id=reading["id"])
    upload = tmp_path / "upload.txt"
    upload.write_text("Uploaded once.")
    done = add(db, admin, profile, upload)
    run_reading(db, profile=profile, user=admin)
    with pytest.raises(ValueError, match="Upload it again"):
        retry_reading(db, user=admin, reading_id=done["id"])


def test_folder_walk_leaves_out_hidden_files_and_stops_at_the_limit(db, admin, profile, tmp_path, monkeypatch):
    import othello.reading as reading_mod
    folder = tmp_path / "many"
    folder.mkdir()
    for n in range(5):
        (folder / f"n{n}.txt").write_text(f"Note number {n}.")
    (folder / ".secret.txt").write_text("hidden")
    monkeypatch.setattr(reading_mod, "FOLDER_LIMIT", 3)
    stats = add_folder(db, user=admin, profile=profile, folder=str(folder))
    assert stats["added"] == 3 and stats["stopped_early"]
    flat = add_folder(db, user=admin, profile=profile, folder=str(folder), recursive=False)
    assert flat["already_added"] == 3 and all(".secret" not in r["file_name"] for r in list_readings(db)["readings"])


def test_sound_is_decoded_by_othello_and_given_to_whisper_as_samples(tmp_path):
    # faster-whisper 1.2.1's own decoder passes PyAV 19 an argument it no longer accepts, so Othello decodes.
    from othello.models import ModelError
    from othello.models import transcribe as tr
    video = make_video(tmp_path / "tone.mp4")
    samples = tr.decode_audio(video)
    assert samples.dtype == np.float32 and 2.8 < len(samples) / 16000 < 3.4 and 0.1 < np.abs(samples).max() <= 1.0
    seen = {}

    class Part:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    class FakeWhisper:
        def transcribe(self, audio, **kw):
            seen["audio"] = audio
            return iter([Part(start=0.0, end=1.0, text=" Water at the quay. ")]), Part(language="en", duration=len(audio) / 16000)

    tr._loaded["fake-size"] = FakeWhisper()
    try:
        result = tr.WhisperLocal("fake-size", offline=True).transcribe(str(video))
        assert isinstance(seen["audio"], np.ndarray) and result.text == "Water at the quay." and result.language == "en"
        with pytest.raises(ModelError, match="no sound"):
            tr.WhisperLocal("fake-size", offline=True).transcribe(str(make_video(tmp_path / "silent.mp4", sound=False)))
    finally:
        tr._loaded.pop("fake-size", None)


def test_adding_a_file_again_and_correcting_a_reading(db, admin, profile, tmp_path):
    from othello.collect import import_items
    note = tmp_path / "harbour_note.txt"
    note.write_text("Shelters opened near the quay.\nMore detail follows.")
    first = add(db, admin, profile, note, origin="folder")
    remove_reading(db, user=admin, reading_id=first["id"])
    again = add(db, admin, profile, note, origin="folder")  # removed, then added again: it is read again
    assert again["id"] == first["id"] and not again["duplicate"] and again["status"] == "pending"
    run_reading(db, profile=profile, user=admin)
    item_id = get_reading(db, first["id"])["item_id"]
    headline = lambda: db.execute("SELECT headline FROM items WHERE id = ?", (item_id,)).fetchone()[0]
    assert headline() == "Shelters opened near the quay."
    write_reading(db, user=admin, reading_id=first["id"], text="Two shelters opened near Portsmouth quay.")
    assert headline() == "Two shelters opened near Portsmouth quay."  # the headline follows the correction
    db.execute("UPDATE items SET headline = 'A headline a person chose' WHERE id = ?", (item_id,))
    write_reading(db, user=admin, reading_id=first["id"], text="Three shelters opened.")
    assert headline() == "A headline a person chose"  # but never replaces one a person set

    post = import_items(db, kind="social", user=admin, rows=[{"platform": "tiktok", "post_url": "https://www.tiktok.com/@b/video/2",
                                                              "caption": "Quay", "posted_at": "2026-11-27T09:00:00Z"}])["new_ids"][0]
    kw, _, _ = factories()
    video = add(db, admin, profile, make_video(tmp_path / "post.mp4"), item_id=post)
    run_reading(db, profile=profile, user=admin, **kw)
    transcript = lambda: db.execute("SELECT transcript FROM items WHERE id = ?", (post,)).fetchone()[0]
    assert transcript().startswith("The water rose fast")
    write_reading(db, user=admin, reading_id=video["id"], text="The water rose fast at the quay, a resident says.")
    assert transcript() == "The water rose fast at the quay, a resident says."
    db.execute("UPDATE items SET transcript = 'Typed by a person' WHERE id = ?", (post,))
    write_reading(db, user=admin, reading_id=video["id"], text="Another correction.")
    assert transcript() == "Typed by a person"


def test_frames_without_speech_do_not_become_a_transcript(db, admin, profile, tmp_path):
    from othello.collect import import_items
    post = import_items(db, kind="social", user=admin, rows=[{"platform": "x", "post_url": "https://x.com/c/status/3",
                                                              "caption": "Flood", "posted_at": "2026-11-27T09:00:00Z"}])["new_ids"][0]
    no_speech = with_settings(profile, {"models": {"transcribe": {"provider": "none", "model": ""}}})
    kw, _, _ = factories()
    reading = add(db, admin, no_speech, make_video(tmp_path / "silent-ish.mp4"), item_id=post)
    run_reading(db, profile=no_speech, user=admin, **kw)
    assert get_reading(db, reading["id"])["text"].startswith("What the video shows:")
    assert db.execute("SELECT transcript FROM items WHERE id = ?", (post,)).fetchone()[0] is None
