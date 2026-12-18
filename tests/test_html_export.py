"""Verification for the HTML-export pipeline — no video rendering anywhere.

Run with:  pytest tests/ -q
"""
from __future__ import annotations

import json
import re
import subprocess
import wave
from pathlib import Path

import pytest

import app.pipeline as pipeline
from app import html_video, store, subtitles, tts
from app.config import settings

REPO = Path(__file__).resolve().parent.parent

# Tokens that must never appear in code/docs: they belong to the removed
# Playwright/FFmpeg renderer or to MP4-rendering claims.
BANNED = [
    "playwright", "sync_playwright", "moviepy", "imageio", "chromium",
    "finalvideo", "video.mp4", "record_html", "libx264", "lavfi",
    "rendering video", "renders the video", "recorded in real time", "burned-in",
]
BANNED_FILES = [
    "app/pipeline.py", "app/html_video.py", "app/subtitles.py", "app/main.py",
    "app/store.py", "app/tts.py", "app/youtube.py",
    "static/app.js", "static/index.html", "static/style.css",
    "requirements.txt", "Dockerfile", "README.md",
    "notebooks/Storyteller_Colab.ipynb",
]

SRC_RE = re.compile(r'(?:src|href)="([^"]+)"')


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def write_wav(path: Path, seconds: float = 2.0, rate: int = 8000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return path


def write_mp3(path: Path, seconds: float = 2.0, with_id3: bool = False) -> Path:
    """Synthesize a parseable CBR MP3: ID3v2 tag (optional) + silent frames."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sr, br_kbps = 44100, 128
    frame_len = 144 * br_kbps * 1000 // sr  # 417 bytes, no padding
    samples_per_frame = 1152
    # MPEG1, Layer III, no CRC, 128 kbps (idx 9), 44100 Hz (idx 0), mono
    header = bytes([0xFF, 0xFB, 0x90, 0xC4])
    body = b""
    for _ in range(int(seconds * sr / samples_per_frame)):
        body += header + b"\x00" * (frame_len - 4)
    data = b""
    if with_id3:
        payload = b"\x00" * 128
        size = len(payload)
        syncsafe = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F,
                          (size >> 7) & 0x7F, size & 0x7F])
        data += b"ID3\x03\x00\x00" + syncsafe + payload
    path.write_bytes(data + body)
    return path


def make_scene_files(root: Path, n: int = 3) -> tuple[list[dict], list[dict]]:
    images, audios = [], []
    for i in range(n):
        img = root / "Images" / f"scene_{i + 1:02d}.jpg"
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32 + b"\xff\xd9")
        images.append({"path": str(img)})
        aud = write_wav(root / "Audio" / f"scene_{i + 1:02d}.mp3", seconds=1.5 + i)
        audios.append({"path": str(aud), "text": f"Narration line {i + 1}.",
                       "duration_sec": 1.5 + i, "engine": "test"})
    return images, audios


# --------------------------------------------------------------------------
# 1. duration probing (pure Python)
# --------------------------------------------------------------------------
def test_probe_duration_wav(tmp_path):
    p = write_wav(tmp_path / "a.wav", seconds=2.5)
    assert tts.probe_duration(p) == pytest.approx(2.5, abs=0.05)


def test_probe_duration_mp3_with_and_without_id3(tmp_path):
    p = write_mp3(tmp_path / "a.mp3", seconds=2.0, with_id3=True)
    assert tts.probe_duration(p) == pytest.approx(2.0, abs=0.1)
    p2 = write_mp3(tmp_path / "b.mp3", seconds=3.0, with_id3=False)
    assert tts.probe_duration(p2) == pytest.approx(3.0, abs=0.1)


def test_probe_duration_missing_empty_unparseable(tmp_path):
    assert tts.probe_duration(tmp_path / "missing.mp3") == 3.0
    empty = tmp_path / "empty.mp3"
    empty.write_bytes(b"")
    assert tts.probe_duration(empty) == 3.0
    junk = tmp_path / "junk.mp3"
    junk.write_bytes(b"not audio at all" * 10)
    assert tts.probe_duration(junk) > 0  # size-based fallback, still positive


# --------------------------------------------------------------------------
# 2. HTML builder: assets, captions, relative paths, controls
# --------------------------------------------------------------------------
def test_build_export_layout_and_relative_paths(tmp_path):
    images, audios = make_scene_files(tmp_path, n=3)
    captions = ['First <b>caption</b> & "quotes"', "Second 'caption'", "Third"]
    out = tmp_path / "HTML"
    index = html_video.build_export(images, audios, out, title="T <topic>", captions=captions)

    assert index == out / "index.html" and index.is_file()
    page = index.read_text(encoding="utf-8")

    # every referenced asset is a bare relative filename that exists beside the page
    refs = SRC_RE.findall(page)
    assert len(refs) == 6, refs  # 3 images + 3 narration files
    for ref in refs:
        assert "://" not in ref and not ref.startswith("/") and "\\" not in ref, ref
        assert "localhost" not in ref and "file://" not in ref
        assert (out / ref).is_file(), ref

    # scene images use the documented scene_<i>.<ext> naming
    assert (out / "scene_0.jpg").is_file()
    assert (out / "scene_2.jpg").is_file()
    # narration sits beside the page too (single-scene projects use narration.mp3)
    assert any(r.startswith("narration") for r in refs)

    # captions are present AND escaped
    assert "First &lt;b&gt;caption&lt;/b&gt; &amp; &quot;quotes&quot;" in page
    assert "<b>caption</b>" not in page
    assert "Second &#x27;caption&#x27;" in page or "Second &#39;caption&#39;" in page

    # widescreen stage + controls
    assert "1920" in page and "1080" in page
    assert 'id="startBtn"' in page and "Start" in page
    assert 'id="pauseBtn"' in page and 'id="replayBtn"' in page

    # one positive duration per scene
    m = re.search(r"const DURATIONS = (\[[^\]]*\])", page)
    assert m, "durations array missing"
    durations = json.loads(m.group(1))
    assert len(durations) == 3 and all(d > 0 for d in durations)


def test_build_export_single_scene_uses_narration_mp3_name(tmp_path):
    images, audios = make_scene_files(tmp_path, n=1)
    out = tmp_path / "HTML"
    index = html_video.build_export(images, audios, out)
    page = index.read_text(encoding="utf-8")
    refs = SRC_RE.findall(page)
    assert any(r == "narration.mp3" for r in refs), refs
    assert (out / "narration.mp3").is_file()


def test_build_export_caption_falls_back_to_audio_text(tmp_path):
    images, audios = make_scene_files(tmp_path, n=2)
    audios[0]["text"] = 'Audio says <i>hello</i> & "bye"'
    out = tmp_path / "HTML"
    index = html_video.build_export(images, audios, out)  # no captions arg
    page = index.read_text(encoding="utf-8")
    assert "Audio says &lt;i&gt;hello&lt;/i&gt; &amp; &quot;bye&quot;" in page


def test_build_export_validation(tmp_path):
    images, audios = make_scene_files(tmp_path, n=2)
    with pytest.raises(ValueError):
        html_video.build_export(images, audios[:1], tmp_path / "H")
    with pytest.raises(ValueError):
        html_video.build_export([], [], tmp_path / "H")
    with pytest.raises(ValueError):
        html_video.build_export(images, audios, tmp_path / "H", captions=["only one"])
    broken = [dict(images[0]), {"path": str(tmp_path / "nope.jpg")}]
    with pytest.raises(FileNotFoundError):
        html_video.build_export(broken, audios, tmp_path / "H")


def test_srt_sidecar(tmp_path):
    scenes = [{"narration": "Hello world " * 8}, {"narration": "Second scene."}]
    dest = tmp_path / "Subtitles" / "captions.srt"
    out = subtitles.build_srt(scenes, [4.0, 2.5], dest)
    assert out == dest and dest.is_file()
    text = dest.read_text(encoding="utf-8")
    assert text.startswith("1\n00:00:00,000 --> 00:00:04,000")
    assert "\n2\n00:00:04,000 --> 00:00:06,500\n" in text
    assert "Second scene." in text


# --------------------------------------------------------------------------
# 2b. read-aloud (Web Speech API) + narration timeouts
# --------------------------------------------------------------------------
def test_player_reads_captions_out_loud(tmp_path):
    images, audios = make_scene_files(tmp_path, n=2)
    out = tmp_path / "HTML"
    index = html_video.build_export(images, audios, out,
                                    captions=["One", "Two"], lang="fr")
    page = index.read_text(encoding="utf-8")
    for token in ("window.speechSynthesis", "SpeechSynthesisUtterance", "speakScene",
                  "speechSynthesis.cancel", "speechSynthesis.pause", "speechSynthesis.resume",
                  "readAloud()"):
        assert token in page, f"player missing {token!r}"
    assert '<html lang="fr">' in page
    assert "u.lang = document.documentElement.lang" in page
    # real narration audio is still preferred when available
    assert any(r.startswith("narration") for r in SRC_RE.findall(page))


def test_silent_narration_becomes_read_aloud(tmp_path):
    """Engine 'silent' takes must not ship silence — the page reads them aloud."""
    images, audios = make_scene_files(tmp_path, n=2)
    for a in audios:
        a["engine"] = "silent"
    out = tmp_path / "HTML"
    index = html_video.build_export(images, audios, out, captions=["One", "Two"])
    page = index.read_text(encoding="utf-8")

    refs = SRC_RE.findall(page)
    assert len(refs) == 2 and all(r.startswith("scene_") for r in refs), refs
    assert 'src="narration' not in page
    assert not list(out.glob("narration*"))
    # one audio element per scene keeps index alignment (no src → read-aloud path)
    assert page.count("<audio") == 2
    durations = json.loads(re.search(r"const DURATIONS = (\[[^\]]*\])", page).group(1))
    assert len(durations) == 2 and all(d > 0 for d in durations)


def test_ui_stage_label_says_read_aloud():
    js = (REPO / "static" / "app.js").read_text(encoding="utf-8")
    assert "Reading out loud" in js
    assert "Recording voice" not in js


def test_edge_tts_has_hard_timeout(monkeypatch, tmp_path):
    import asyncio
    import sys
    import time
    import types

    from app import tts as tts_mod

    fake = types.ModuleType("edge_tts")

    class HangingComm:
        def __init__(self, text, voice):
            pass

        async def save(self, path):
            await asyncio.sleep(30)

    fake.Communicate = HangingComm
    monkeypatch.setitem(sys.modules, "edge_tts", fake)
    monkeypatch.setattr(tts_mod, "EDGE_TIMEOUT", 0.3)

    t0 = time.monotonic()
    ok = asyncio.run(tts_mod._edge("hi", "en-US-AriaNeural", tmp_path / "x.mp3"))
    assert ok is False
    assert time.monotonic() - t0 < 5, "edge fallback must not hang"

    class QuickComm:
        def __init__(self, text, voice):
            pass

        async def save(self, path):
            Path(path).write_bytes(b"0" * 2000)

    fake.Communicate = QuickComm
    assert asyncio.run(tts_mod._edge("hi", "en-US-AriaNeural", tmp_path / "y.mp3")) is True

    # gTTS also gets a hard request timeout
    import inspect
    assert "timeout=GTTS_TIMEOUT" in inspect.getsource(tts_mod._gtts)


# --------------------------------------------------------------------------
# 3. no rendering/recording code anywhere
# --------------------------------------------------------------------------
def test_renderer_modules_are_gone():
    assert not (REPO / "app" / "record.py").exists(), "Playwright renderer still present"
    assert not (REPO / "app" / "video.py").exists(), "video assembly module still present"


def test_no_rendering_tokens_in_sources():
    for rel in BANNED_FILES:
        text = (REPO / rel).read_text(encoding="utf-8").lower()
        for token in BANNED:
            assert token not in text, f"{rel} contains banned token {token!r}"


def test_pipeline_does_not_import_rendering_code():
    src = (REPO / "app" / "pipeline.py").read_text(encoding="utf-8")
    assert "subprocess" not in src
    assert "video_mod" not in src and "record_mod" not in src
    assert "import video" not in src and "import record" not in src
    assert "from .video" not in src and "from .record" not in src
    # html builder must be pure file-writing
    hsrc = (REPO / "app" / "html_video.py").read_text(encoding="utf-8")
    assert "subprocess" not in hsrc and "playwright" not in hsrc.lower()
    # requirements / docker no longer pull renderers
    req = (REPO / "requirements.txt").read_text(encoding="utf-8").lower()
    for pkg in ("playwright", "moviepy", "imageio", "ffmpeg"):
        assert pkg not in req
    docker = (REPO / "Dockerfile").read_text(encoding="utf-8").lower()
    assert "ffmpeg" not in docker


# --------------------------------------------------------------------------
# 4. end-to-end pipeline: stages, resume-safety, no shell-outs
# --------------------------------------------------------------------------
@pytest.fixture()
def offline_pipeline(tmp_path, monkeypatch):
    """Run the real pipeline with network/TTS/thumbnail stages stubbed out."""
    monkeypatch.setattr(settings, "projects_dir", tmp_path / "projects")
    calls = {k: 0 for k in
             ("research", "script", "images", "narration", "thumbnail", "metadata")}

    def fake_research(topic):
        calls["research"] += 1
        return {"title": topic, "summary": "Summary.", "facts": ["Fact."],
                "sources": ["https://example.org"]}

    def fake_script(topic, research, duration_sec, language="en", description=""):
        calls["script"] += 1
        scenes = [{"n": i + 1, "narration": f"Scene number {i + 1} narration.",
                   "visual_query": "q", "duration_sec": 5} for i in range(3)]
        return {"full_text": "\n\n".join(s["narration"] for s in scenes),
                "scenes": scenes, "engine": "test"}

    def fake_images(scenes, dest_dir, w, h):
        calls["images"] += 1
        dest_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for i in range(len(scenes)):
            f = dest_dir / f"scene_{i + 1:02d}.jpg"
            f.write_bytes(b"\xff\xd8\xff\xd9")
            out.append({"path": str(f), "source": "test", "license": "test", "title": "t"})
        return out

    def fake_tts(scenes, dest_dir, voice_key, language):
        calls["narration"] += 1
        dest_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for i, s in enumerate(scenes):
            f = write_wav(dest_dir / f"scene_{i + 1:02d}.wav", seconds=1.5 + i)
            out.append({"path": str(f), "engine": "test",
                        "duration_sec": 1.5 + i, "text": s["narration"]})
        return out

    def fake_thumb(topic, bg, dest, text=None):
        calls["thumbnail"] += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"\xff\xd8\xff\xd9")
        return dest

    def fake_meta(topic, research, duration_sec, fmt, language="en"):
        calls["metadata"] += 1
        return {"title": topic, "description": "Desc.", "tags": ["tag"],
                "hashtags": [], "category": "Education"}

    monkeypatch.setattr(pipeline.research_mod, "research", fake_research)
    monkeypatch.setattr(pipeline.script_mod, "build_script", fake_script)
    monkeypatch.setattr(pipeline.images_mod, "collect_images", fake_images)
    monkeypatch.setattr(pipeline.tts_mod, "synthesize_all", fake_tts)
    monkeypatch.setattr(pipeline.thumbnail_mod, "make_thumbnail", fake_thumb)
    monkeypatch.setattr(pipeline.metadata_mod, "build_metadata", fake_meta)

    # Any shell-out during the pipeline run = failure (no ffmpeg/playwright).
    def boom(*args, **kwargs):
        raise AssertionError(f"pipeline must not shell out: {args[:2]}")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    return calls


def test_pipeline_end_to_end_produces_html_export(offline_pipeline):
    calls = offline_pipeline
    p = store.create_project("Why is the sky blue?", duration_sec=60)
    pipeline.run_pipeline(p.id)
    p = store.get_project(p.id)

    assert p.status == "awaiting_approval", p.error
    assert p.progress == 100
    expected = {"research", "script", "images", "narration",
                "subtitles", "html", "thumbnail", "metadata"}
    assert set(p.stages_done) == expected

    # HTML export exists with all assets and relative references
    index = Path(p.data["html"])
    assert index == p.dir / "HTML" / "index.html" and index.is_file()
    page = index.read_text(encoding="utf-8")
    refs = SRC_RE.findall(page)
    assert len(refs) == 6
    for ref in refs:
        assert "://" not in ref and not ref.startswith("/")
        assert (index.parent / ref).is_file()
    for caption in ("Scene number 1 narration.", "Scene number 2 narration.",
                    "Scene number 3 narration."):
        assert caption in page

    # SRT sidecar preserved
    srt = Path(p.data["srt"])
    assert srt == p.dir / "Subtitles" / "captions.srt" and srt.is_file()
    assert "Scene number 1" in srt.read_text(encoding="utf-8")

    # no MP4 anywhere in the project
    assert not list(p.dir.rglob("*.mp4"))
    assert not (p.dir / "FinalVideo").exists()

    # every stage ran exactly once
    assert all(v == 1 for v in calls.values()), calls

    # --- re-run: everything is skipped, nothing re-runs ---
    pipeline.run_pipeline(p.id)
    p2 = store.get_project(p.id)
    assert p2.status == "awaiting_approval"
    assert all(v == 1 for v in calls.values()), f"stage re-ran: {calls}"

    # --- resume: only the HTML stage re-runs when it alone is missing ---
    import shutil
    done = [s for s in p2.stages_done if s != "html"]
    store.update(p.id, stages_done=done, status="pending")
    shutil.rmtree(p2.dir / "HTML")
    pipeline.run_pipeline(p.id)
    p3 = store.get_project(p.id)
    assert p3.status == "awaiting_approval", p3.error
    assert "html" in p3.stages_done
    assert (p3.dir / "HTML" / "index.html").is_file()
    assert all(v == 1 for v in calls.values()), f"unrelated stage re-ran: {calls}"


def test_html_asset_endpoint_serves_export_with_relative_paths(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from app import main as main_mod

    monkeypatch.setattr(settings, "projects_dir", tmp_path / "projects")
    p = store.create_project("Endpoint test")
    html_dir = p.dir / "HTML"
    html_dir.mkdir(parents=True, exist_ok=True)
    (html_dir / "index.html").write_text("<html>player</html>", encoding="utf-8")
    (html_dir / "scene_0.jpg").write_bytes(b"\xff\xd8\xff\xd9")

    r = main_mod.serve_html_asset(p.id, "")
    assert str(r.path).endswith("index.html") and r.media_type.startswith("text/html")
    r2 = main_mod.serve_html_asset(p.id, "scene_0.jpg")
    assert str(r2.path).endswith("scene_0.jpg")

    # path traversal must be rejected
    with pytest.raises(HTTPException) as exc:
        main_mod.serve_html_asset(p.id, "../../project.json")
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        main_mod.serve_html_asset(p.id, "nope.html")
    assert exc.value.status_code == 404


def test_publish_requires_html_export_and_reports_honestly(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from app import main as main_mod

    monkeypatch.setattr(settings, "projects_dir", tmp_path / "projects")
    monkeypatch.setattr(main_mod.yt_mod, "is_configured", lambda: False)
    p = store.create_project("Publish test")
    store.update(p.id, status="awaiting_approval")

    # no HTML export yet → clear 400, not a bogus "video missing" error
    with pytest.raises(HTTPException) as exc:
        main_mod.publish(p.id, main_mod.PublishRequest())
    assert exc.value.status_code == 400
    assert "HTML export missing" in exc.value.detail

    # with the export present → manual package + honest (no-MP4) message
    html_dir = p.dir / "HTML"
    html_dir.mkdir(parents=True, exist_ok=True)
    index = html_dir / "index.html"
    index.write_text("<html></html>", encoding="utf-8")
    proj = store.get_project(p.id)
    store.update(p.id, data={**proj.data, "html": str(index)})

    res = main_mod.publish(p.id, main_mod.PublishRequest())
    assert res["published"] is False and res["manual"] is True
    assert "No MP4 is rendered by design" in res["message"]
    checklist = (p.dir / "Metadata" / "manual_upload" / "upload_checklist.txt").read_text(
        encoding="utf-8")
    assert "screen recording" in checklist  # honest upload step, not "the MP4 file"


def test_stage_names_agree_between_store_and_ui():
    js = (REPO / "static" / "app.js").read_text(encoding="utf-8")
    m = re.search(r"const STAGES = \[([^\]]*)\]", js)
    assert m, "STAGES not found in app.js"
    js_stages = set(re.findall(r'"([^"]+)"', m.group(1)))
    assert js_stages == {s for s in store.STAGES if s != "done"}
    assert "html" in store.STAGES and "video" not in store.STAGES


# --------------------------------------------------------------------------
# 5. completion messaging no longer claims an MP4 render
# --------------------------------------------------------------------------
def test_ui_and_docs_do_not_claim_mp4_rendering():
    for rel in BANNED_FILES:
        text = (REPO / rel).read_text(encoding="utf-8").lower()
        for token in BANNED:
            assert token not in text, f"{rel} still claims/uses {token!r}"

    js = (REPO / "static" / "app.js").read_text(encoding="utf-8")
    assert "previewVideo" not in js
    assert "HTML export ready" in js
    assert "html/index.html" in js

    ui = (REPO / "static" / "index.html").read_text(encoding="utf-8")
    assert "previewVideo" not in ui
    assert "HTML export ready" in ui
    assert "record your screen" in ui

    main = (REPO / "app" / "main.py").read_text(encoding="utf-8")
    assert "No MP4 is rendered by design" in main
    assert "Video file missing" not in main
