"""Verification for StorytellerZ — a renderer-free, rebranded full pipeline.

Run with:  pytest storytellerz/tests -q
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import wave
from pathlib import Path

import pytest

# Make `import storytellerz` work no matter how pytest was invoked.
PKG_DIR = Path(__file__).resolve().parents[1]
REPO = PKG_DIR.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import storytellerz.pipeline as zpipeline          # noqa: E402
from storytellerz import config, html_video, store, subtitles, tts  # noqa: E402
from storytellerz.config import settings           # noqa: E402

SRC_RE = re.compile(r'(?:src|href)="([^"]+)"')
RENDERER_TOKENS = [
    "playwright", "sync_playwright", "moviepy", "imageio", "chromium",
    "finalvideo", "video.mp4", "record_html", "libx264", "lavfi",
    "rendering video", "renders the video", "recorded in real time",
]


def z_files() -> list[Path]:
    """Code + UI files only — skips the README (names the renderer it avoids)
    and this test file itself (holds the banned-token lists)."""
    return [p for p in PKG_DIR.rglob("*")
            if p.is_file() and p.suffix in (".py", ".html", ".js", ".css", ".txt")
            and "tests" not in p.relative_to(PKG_DIR).parts]


def write_wav(path: Path, seconds: float = 2.0, rate: int = 8000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return path


# --------------------------------------------------------------------------
# 1. package identity, branding, no renderer
# --------------------------------------------------------------------------
def test_package_imports_and_is_self_contained():
    import storytellerz
    import storytellerz.main

    assert storytellerz.__version__
    assert storytellerz.main.app.title == "StorytellerZ"
    # static UI lives inside the package, not the sibling Storyteller app
    static = Path(storytellerz.main.STATIC)
    assert static == PKG_DIR / "static" and static.is_dir()
    assert (static / "index.html").is_file()


def test_projects_dir_is_separate_from_storyteller():
    assert settings.projects_dir == REPO / "projects_storytellerz"
    # env override still honored
    assert config.Settings().projects_dir is not None  # dataclass still constructs


def test_branding_everywhere_no_bare_storyteller():
    offenders = []
    for f in z_files():
        text = f.read_text(encoding="utf-8")
        for i, line in enumerate(text.splitlines(), 1):
            if re.search(r"Storyteller(?!Z)", line):
                offenders.append(f"{f.relative_to(REPO)}:{i}: {line.strip()}")
    assert not offenders, "unbranded leftovers:\n" + "\n".join(offenders)

    ui = (PKG_DIR / "static" / "index.html").read_text(encoding="utf-8")
    assert "<title>StorytellerZ" in ui
    assert "StorytellerZ</span>" in ui  # header brand


def test_no_renderer_code_or_claims():
    for f in z_files():
        text = f.read_text(encoding="utf-8").lower()
        for token in RENDERER_TOKENS:
            assert token not in text, f"{f.name} contains {token!r}"
    # pipeline imports no rendering modules and never shells out
    src = (PKG_DIR / "pipeline.py").read_text(encoding="utf-8")
    assert "subprocess" not in src
    assert "record" not in src.replace("record your screen", "")
    # stages match the renderer-free design
    assert "html" in store.STAGES and "video" not in store.STAGES


def test_colab_notebook_launches_storytellerz():
    """The Colab launcher must exist and wire up StorytellerZ, not the old app."""
    nb_path = REPO / "notebooks" / "StorytellerZ_Colab.ipynb"
    assert nb_path.is_file(), "StorytellerZ Colab notebook missing"
    raw = nb_path.read_text(encoding="utf-8")
    nb = json.loads(raw)
    assert nb["nbformat"] == 4 and len(nb["cells"]) == 9

    low = raw.lower()
    for banned in RENDERER_TOKENS + ["app.main:app", "-m app."]:
        assert banned not in low, f"notebook contains {banned!r}"
    for required in ("storytellerz.main:app", "python -m storytellerz.youtube_auth",
                     "from storytellerz.config", "from storytellerz.tts",
                     "from storytellerz.images"):
        assert required in low, f"notebook missing {required!r}"

    # bare 'Storyteller' allowed only where it is the GitHub repo name/path
    stripped = raw.replace("mohamtur1/Storyteller", "").replace("/content/Storyteller", "")
    assert not re.search(r"Storyteller(?!Z)", stripped), "unbranded leftover in notebook"

    # projects archive under the StorytellerZ Drive folder
    assert "MyDrive/StorytellerZ/Projects" in raw
    for c in nb["cells"]:
        assert c["source"]
        if c["cell_type"] == "code":
            assert c["outputs"] == [] and c["execution_count"] is None


# --------------------------------------------------------------------------
# 2. HTML export builder
# --------------------------------------------------------------------------
def test_build_export_layout_and_relative_paths(tmp_path):
    imgs, auds = [], []
    for i in range(3):
        img = tmp_path / f"Images" / f"scene_{i + 1:02d}.jpg"
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b"\xff\xd8\xff\xd9")
        imgs.append({"path": str(img)})
        aud = write_wav(tmp_path / "Audio" / f"scene_{i + 1:02d}.mp3", seconds=1.5 + i)
        auds.append({"path": str(aud), "text": f"Line {i + 1} <b>bold</b> & more",
                     "duration_sec": 1.5 + i})

    out = tmp_path / "HTML"
    index = html_video.build_export(imgs, auds, out, title="Zed & Co",
                                    captions=[a["text"] for a in auds])
    page = index.read_text(encoding="utf-8")

    refs = SRC_RE.findall(page)
    assert len(refs) == 6
    for ref in refs:
        assert "://" not in ref and not ref.startswith("/")
        assert (out / ref).is_file()
    assert "Line 1 &lt;b&gt;bold&lt;/b&gt; &amp; more" in page
    assert "<b>bold</b>" not in page
    assert 'id="startBtn"' in page and "1920" in page and "1080" in page
    assert "<title>Zed &amp; Co</title>" in page
    durations = json.loads(re.search(r"const DURATIONS = (\[[^\]]*\])", page).group(1))
    assert len(durations) == 3 and all(d > 0 for d in durations)


def test_srt_sidecar(tmp_path):
    scenes = [{"narration": "Hello from StorytellerZ."}, {"narration": "Second."}]
    dest = tmp_path / "Subtitles" / "captions.srt"
    out = subtitles.build_srt(scenes, [3.0, 2.0], dest)
    text = out.read_text(encoding="utf-8")
    assert text.startswith("1\n00:00:00,000 --> 00:00:03,000")
    assert "Hello from StorytellerZ." in text


# --------------------------------------------------------------------------
# 2b. read-aloud (Web Speech API) + narration timeouts
# --------------------------------------------------------------------------
def test_player_reads_captions_out_loud(tmp_path):
    imgs, auds = [], []
    for i in range(2):
        img = tmp_path / f"scene_{i + 1:02d}.jpg"
        img.write_bytes(b"\xff\xd8\xff\xd9")
        imgs.append({"path": str(img)})
        aud = write_wav(tmp_path / f"aud_{i + 1:02d}.mp3", seconds=1.5 + i)
        auds.append({"path": str(aud), "text": f"Line {i + 1}",
                     "duration_sec": 1.5 + i, "engine": "test"})

    out = tmp_path / "HTML"
    index = html_video.build_export(imgs, auds, out,
                                    captions=["One", "Two"], lang="fr")
    page = index.read_text(encoding="utf-8")
    for token in ("window.speechSynthesis", "SpeechSynthesisUtterance", "speakScene",
                  "speechSynthesis.cancel", "speechSynthesis.pause", "speechSynthesis.resume",
                  "readAloud()"):
        assert token in page, f"player missing {token!r}"
    assert '<html lang="fr">' in page
    assert "u.lang = document.documentElement.lang" in page
    assert any(r.startswith("narration") for r in SRC_RE.findall(page))


def test_silent_narration_becomes_read_aloud(tmp_path):
    """Engine 'silent' takes must not ship silence — the page reads them aloud."""
    imgs, auds = [], []
    for i in range(2):
        img = tmp_path / f"scene_{i + 1:02d}.jpg"
        img.write_bytes(b"\xff\xd8\xff\xd9")
        imgs.append({"path": str(img)})
        aud = write_wav(tmp_path / f"aud_{i + 1:02d}.mp3", seconds=1.5 + i)
        auds.append({"path": str(aud), "text": f"Line {i + 1}",
                     "duration_sec": 1.5 + i, "engine": "silent"})

    out = tmp_path / "HTML"
    index = html_video.build_export(imgs, auds, out, captions=["One", "Two"])
    page = index.read_text(encoding="utf-8")

    refs = SRC_RE.findall(page)
    assert len(refs) == 2 and all(r.startswith("scene_") for r in refs), refs
    assert 'src="narration' not in page
    assert not list(out.glob("narration*"))
    assert page.count("<audio") == 2
    durations = json.loads(re.search(r"const DURATIONS = (\[[^\]]*\])", page).group(1))
    assert len(durations) == 2 and all(d > 0 for d in durations)


def test_ui_stage_label_says_read_aloud():
    js = (PKG_DIR / "static" / "app.js").read_text(encoding="utf-8")
    assert "Reading out loud" in js
    assert "Recording voice" not in js


def test_edge_tts_has_hard_timeout(monkeypatch, tmp_path):
    import asyncio
    import inspect
    import time
    import types

    fake = types.ModuleType("edge_tts")

    class HangingComm:
        def __init__(self, text, voice):
            pass

        async def save(self, path):
            await asyncio.sleep(30)

    fake.Communicate = HangingComm
    monkeypatch.setitem(sys.modules, "edge_tts", fake)
    monkeypatch.setattr(tts, "EDGE_TIMEOUT", 0.3)

    t0 = time.monotonic()
    ok = asyncio.run(tts._edge("hi", "en-US-AriaNeural", tmp_path / "x.mp3"))
    assert ok is False
    assert time.monotonic() - t0 < 5, "edge fallback must not hang"

    class QuickComm:
        def __init__(self, text, voice):
            pass

        async def save(self, path):
            Path(path).write_bytes(b"0" * 2000)

    fake.Communicate = QuickComm
    assert asyncio.run(tts._edge("hi", "en-US-AriaNeural", tmp_path / "y.mp3")) is True
    assert "timeout=GTTS_TIMEOUT" in inspect.getsource(tts._gtts)


# --------------------------------------------------------------------------
# 3. end-to-end pipeline (network stages stubbed, shell-outs forbidden)
# --------------------------------------------------------------------------
@pytest.fixture()
def offline_pipeline(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "projects_dir", tmp_path / "projectsZ")
    calls = {k: 0 for k in
             ("research", "script", "images", "narration", "thumbnail", "metadata")}

    def fake_research(topic):
        calls["research"] += 1
        return {"title": topic, "summary": "S", "facts": ["F"], "sources": ["https://e.org"]}

    def fake_script(topic, research, duration_sec, language="en", description=""):
        calls["script"] += 1
        scenes = [{"n": i + 1, "narration": f"Z scene {i + 1}.",
                   "visual_query": "q", "duration_sec": 5} for i in range(2)]
        return {"full_text": "\n\n".join(s["narration"] for s in scenes),
                "scenes": scenes, "engine": "test"}

    def fake_images(scenes, dest_dir, w, h):
        calls["images"] += 1
        dest_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for i in range(len(scenes)):
            f = dest_dir / f"scene_{i + 1:02d}.jpg"
            f.write_bytes(b"\xff\xd8\xff\xd9")
            out.append({"path": str(f), "source": "t", "license": "t", "title": "t"})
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
        return {"title": topic, "description": "D", "tags": ["t"],
                "hashtags": [], "category": "Education"}

    monkeypatch.setattr(zpipeline.research_mod, "research", fake_research)
    monkeypatch.setattr(zpipeline.script_mod, "build_script", fake_script)
    monkeypatch.setattr(zpipeline.images_mod, "collect_images", fake_images)
    monkeypatch.setattr(zpipeline.tts_mod, "synthesize_all", fake_tts)
    monkeypatch.setattr(zpipeline.thumbnail_mod, "make_thumbnail", fake_thumb)
    monkeypatch.setattr(zpipeline.metadata_mod, "build_metadata", fake_meta)

    def boom(*args, **kwargs):
        raise AssertionError(f"pipeline must not shell out: {args[:2]}")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    return calls


def test_pipeline_end_to_end_produces_html_export(offline_pipeline):
    calls = offline_pipeline
    p = store.create_project("Why is the sky blue?", duration_sec=60)
    zpipeline.run_pipeline(p.id)
    p = store.get_project(p.id)

    assert p.status == "awaiting_approval", p.error
    expected = {"research", "script", "images", "narration",
                "subtitles", "html", "thumbnail", "metadata"}
    assert set(p.stages_done) == expected

    index = Path(p.data["html"])
    assert index == p.dir / "HTML" / "index.html" and index.is_file()
    page = index.read_text(encoding="utf-8")
    refs = SRC_RE.findall(page)
    assert len(refs) == 4  # 2 images + 2 narration files
    for ref in refs:
        assert (index.parent / ref).is_file()
    assert "Z scene 1." in page and "Z scene 2." in page
    assert "<title>Why is the sky blue?</title>" in page

    assert Path(p.data["srt"]).is_file()
    assert not list(p.dir.rglob("*.mp4"))
    assert not (p.dir / "FinalVideo").exists()
    assert all(v == 1 for v in calls.values()), calls

    # resume: full re-run skips everything…
    zpipeline.run_pipeline(p.id)
    assert all(v == 1 for v in calls.values()), f"stage re-ran: {calls}"

    # …and only the HTML stage re-runs when it alone is missing
    import shutil
    done = [s for s in store.get_project(p.id).stages_done if s != "html"]
    store.update(p.id, stages_done=done, status="pending")
    shutil.rmtree(p.dir / "HTML")
    zpipeline.run_pipeline(p.id)
    p3 = store.get_project(p.id)
    assert p3.status == "awaiting_approval", p3.error
    assert (p3.dir / "HTML" / "index.html").is_file()
    assert all(v == 1 for v in calls.values()), f"unrelated stage re-ran: {calls}"
