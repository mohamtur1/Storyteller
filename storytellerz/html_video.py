"""Stage E2 — HTML export: a self-contained, playable scene timeline.

Writes ``HTML/index.html`` plus every asset it references (scene images and
per-scene narration audio) beside it, using only relative URLs so the page
works when opened directly from ``file://`` — no web server, no localhost.

The page shows one scene + caption at a time on a 1920×1080 stage, driven by
the project's own narration audio. When narration audio is missing (or was
generated as silence), the browser **reads the caption out loud** with the
Web Speech API (`speechSynthesis`) so the story is always spoken. A clear
Start button provides the user gesture browsers require before audio can play
(and lets you start screen recording first); Pause and Replay controls are
included. This module only writes files — it never launches a browser,
records, or renders video.
"""
from __future__ import annotations

import html
import json
import re
import shutil
from pathlib import Path

from . import tts as tts_mod

HTML_TEMPLATE = """<!doctype html>
<html lang="__LANG__">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  html, body {
    margin: 0; padding: 0; width: 100%; height: 100%;
    overflow: hidden; background: #000;
    font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  }
  #stage {
    position: absolute; top: 50%; left: 50%;
    width: 1920px; height: 1080px;
    transform: translate(-50%, -50%) scale(1);
    transform-origin: center center; background: #000;
  }
  .scene {
    position: absolute; inset: 0; opacity: 0;
    transition: opacity .5s ease; pointer-events: none;
  }
  .scene.active { opacity: 1; }
  .scene img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .caption {
    position: absolute; bottom: 70px; left: 60px; right: 60px;
    box-sizing: border-box; color: #fff; font-size: 52px; font-weight: 600;
    line-height: 1.3; text-align: center;
    text-shadow: 0 2px 12px rgba(0,0,0,.95);
    padding: 22px 28px; background: rgba(0,0,0,.5); border-radius: 16px;
  }
  #overlay {
    position: absolute; inset: 0; z-index: 10;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    gap: 30px; background: rgba(0,0,0,.72);
  }
  #overlay.hidden { display: none; }
  #startBtn {
    font-size: 64px; font-weight: 700; color: #fff; cursor: pointer;
    padding: 36px 90px; border: none; border-radius: 999px;
    background: linear-gradient(135deg, #f59e0b, #ef4444);
    box-shadow: 0 8px 40px rgba(0,0,0,.6);
  }
  #startBtn:hover { transform: scale(1.04); }
  #overlayHint {
    margin: 0; max-width: 1300px; text-align: center;
    color: #cbd5e1; font-size: 30px; line-height: 1.5;
  }
  #controls {
    position: absolute; top: 30px; right: 34px; z-index: 9;
    display: flex; gap: 14px; align-items: center;
    transition: opacity .3s ease;
  }
  #controls.hidden { opacity: 0; pointer-events: none; }
  #controls button, #counter {
    font-size: 26px; padding: 12px 26px; border: none; border-radius: 999px;
    background: rgba(0,0,0,.55); color: #fff;
  }
  #controls button { cursor: pointer; }
  #controls button:hover { background: rgba(0,0,0,.8); }
  #counter { color: #e2e8f0; }
</style>
</head>
<body>
<div id="stage">
__SCENES__
  <div id="controls" class="hidden">
    <button id="pauseBtn" type="button">&#9208; Pause</button>
    <button id="replayBtn" type="button">&#8635; Replay</button>
    <span id="counter">&#8211; / __TOTAL__</span>
  </div>
  <div id="overlay">
    <button id="startBtn" type="button">&#9654; Start</button>
    <p id="overlayHint">Start your screen recording first, then press Start. Scenes, captions and narration play in order on a 1920&times;1080 stage.</p>
  </div>
</div>
__AUDIO__
<script>
"use strict";
const DURATIONS = __DURATIONS__;
const TOTAL = DURATIONS.length;
const stage = document.getElementById("stage");
const scenes = Array.prototype.slice.call(document.querySelectorAll(".scene"));
const audios = Array.prototype.slice.call(document.querySelectorAll("audio.narration"));
const overlay = document.getElementById("overlay");
const startBtn = document.getElementById("startBtn");
const overlayHint = document.getElementById("overlayHint");
const pauseBtn = document.getElementById("pauseBtn");
const replayBtn = document.getElementById("replayBtn");
const counter = document.getElementById("counter");
const controls = document.getElementById("controls");

let idx = -1, playing = false, finished = false;
let timer = null, deadline = 0, remaining = 0, hideTimer = null;

function fit() {
  const k = Math.min(window.innerWidth / 1920, window.innerHeight / 1080);
  stage.style.transform = "translate(-50%, -50%) scale(" + k + ")";
}
window.addEventListener("resize", fit);
fit();

function clearTimer() {
  if (timer !== null) { clearTimeout(timer); timer = null; }
}
function schedule(ms) {
  clearTimer();
  deadline = Date.now() + ms;
  timer = setTimeout(advance, ms);
}
function show(i) {
  for (let j = 0; j < scenes.length; j++) scenes[j].classList.toggle("active", j === i);
  counter.textContent = (i + 1) + " / " + TOTAL;
}
function stopAllAudio() {
  audios.forEach(function (a) {
    try { a.pause(); a.currentTime = 0; } catch (e) { /* not loaded yet */ }
  });
}
let speechToken = 0;
function stopSpeech() {
  speechToken++;
  try { window.speechSynthesis.cancel(); } catch (e) { /* not supported */ }
}
function speakScene(text, i) {
  const synth = window.speechSynthesis;
  if (!synth || !text) { schedule(DURATIONS[i] * 1000); return; }
  const token = speechToken;
  const u = new SpeechSynthesisUtterance(text);
  u.lang = document.documentElement.lang || "en";
  u.onend = function () { if (playing && idx === i && token === speechToken) advance(); };
  u.onerror = function () {
    if (playing && idx === i && token === speechToken) schedule(DURATIONS[i] * 1000);
  };
  try { synth.speak(u); } catch (e) { schedule(DURATIONS[i] * 1000); return; }
  // Safety net: advance even if the utterance events never fire.
  schedule((Math.max(DURATIONS[i], 6) * 2 + 4) * 1000);
}
function poke() {
  if (idx < 0) return;
  controls.classList.remove("hidden");
  if (hideTimer !== null) clearTimeout(hideTimer);
  if (playing) hideTimer = setTimeout(function () { controls.classList.add("hidden"); }, 3000);
}

function startScene(i) {
  clearTimer();
  stopAllAudio();
  stopSpeech();
  idx = i;
  show(i);
  const a = audios[i];
  let scheduled = false;
  const fallback = function (ms) { if (!scheduled) { scheduled = true; schedule(ms); } };
  const readAloud = function () {
    if (scheduled) return;
    scheduled = true;
    const cap = scenes[i] ? scenes[i].querySelector(".caption") : null;
    speakScene(cap ? (cap.textContent || "").trim() : "", i);
  };
  if (a && a.getAttribute("src") && !a.error) {
    a.onended = function () { if (playing && idx === i) advance(); };
    try { a.currentTime = 0; } catch (e) { /* ignore */ }
    let p = null;
    try { p = a.play(); } catch (e) { p = null; }
    if (p && typeof p.then === "function") {
      p.then(function () {
        const d = (isFinite(a.duration) && a.duration > 0) ? a.duration : DURATIONS[i];
        fallback((d + 4) * 1000);
      }).catch(readAloud);
    } else {
      fallback(DURATIONS[i] * 1000);
    }
  } else {
    readAloud();
  }
}

function advance() {
  if (!playing) return;
  if (idx + 1 >= TOTAL) { finish(); return; }
  startScene(idx + 1);
}

function finish() {
  playing = false;
  finished = true;
  clearTimer();
  stopAllAudio();
  stopSpeech();
  startBtn.textContent = "\\u21bb Replay";
  overlayHint.textContent = "Finished \\u2014 press Replay to watch again, or reset your screen recording and start over.";
  overlay.classList.remove("hidden");
  pauseBtn.textContent = "\\u23f8 Pause";
  if (hideTimer !== null) { clearTimeout(hideTimer); hideTimer = null; }
  controls.classList.remove("hidden");
}

function begin() {
  overlay.classList.add("hidden");
  finished = false;
  playing = true;
  pauseBtn.textContent = "\\u23f8 Pause";
  startScene(0);
  poke();
}

startBtn.addEventListener("click", begin);
replayBtn.addEventListener("click", function () { if (idx >= 0 || finished) begin(); });

pauseBtn.addEventListener("click", function () {
  if (playing) {
    playing = false;
    const a = audios[idx];
    if (a) { try { a.pause(); } catch (e) { /* ignore */ } }
    try { window.speechSynthesis.pause(); } catch (e) { /* not supported */ }
    remaining = Math.max(0, deadline - Date.now());
    clearTimer();
    pauseBtn.textContent = "\\u25b6 Resume";
  } else if (idx >= 0 && !finished) {
    playing = true;
    pauseBtn.textContent = "\\u23f8 Pause";
    const a = audios[idx];
    if (a && a.getAttribute("src") && !a.error) { try { a.play(); } catch (e) { /* ignore */ } }
    try { window.speechSynthesis.resume(); } catch (e) { /* not supported */ }
    schedule(remaining);
  }
  poke();
});

document.addEventListener("mousemove", poke);
document.addEventListener("touchstart", poke);

show(0);
</script>
</body>
</html>
"""


def build_export(images: list, audios: list, out_dir: Path, title: str = "",
                 captions: list[str] | None = None, lang: str = "en") -> Path:
    """Write the playable HTML export with every referenced asset beside it.

    ``images``  — one entry per scene (dict with ``path``, or a path).
    ``audios``  — one entry per scene (dict with ``path``/``text``/``duration_sec``
                  /``engine``). Scenes whose engine is ``"silent"`` get **no**
                  audio file — the page reads those captions out loud in the
                  browser (Web Speech API) instead.
    ``captions`` — optional per-scene caption text (falls back to the audio text).
    ``lang``    — BCP-47-ish language code; sets ``<html lang>`` and the
                  read-aloud voice preference.

    Returns the path of the written ``index.html``. All references are
    relative filenames so the page works straight from ``file://``.
    """
    images = list(images or [])
    audios = list(audios or [])
    if not images or len(images) != len(audios):
        raise ValueError("images and audios must be non-empty lists of equal length")
    if captions is not None and len(captions) != len(images):
        raise ValueError("captions must match the number of scenes")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    total = len(images)

    scene_fragments = []
    audio_fragments = []
    durations = []

    for i in range(total):
        # --- Scene image ---
        img = images[i]
        img_path = Path(img["path"] if isinstance(img, dict) else img).expanduser()
        if not img_path.is_file():
            raise FileNotFoundError(f"scene image missing: {img_path}")
        img_suffix = img_path.suffix.lower() or ".jpg"
        img_name = f"scene_{i}{img_suffix}"
        shutil.copy2(img_path, out_dir / img_name)

        # --- Caption (HTML-escaped) ---
        if captions is not None:
            caption = str(captions[i])
        elif isinstance(audios[i], dict):
            caption = str(audios[i].get("text", ""))
        else:
            caption = ""
        caption_html = (f'<div class="caption">{html.escape(caption)}</div>'
                        if caption.strip() else "")
        scene_fragments.append(
            f'  <div class="scene"><img src="{img_name}" alt="">{caption_html}</div>'
        )

        # --- Narration audio (silent takes are skipped: the browser reads
        # those scenes out loud instead of playing silence) ---
        aud = audios[i] if isinstance(audios[i], dict) else {}
        aud_path = Path(aud.get("path", "")).expanduser() if aud.get("path") else None
        audio_name = None
        duration = 0.0
        has_file = bool(aud_path and aud_path.is_file() and aud_path.stat().st_size > 0)
        silent = str(aud.get("engine", "")).lower() == "silent"
        if has_file:
            duration = tts_mod.probe_duration(aud_path)
        if has_file and not silent:
            aud_suffix = aud_path.suffix.lower() or ".mp3"
            audio_name = f"narration{aud_suffix}" if total == 1 else f"narration_{i}{aud_suffix}"
            shutil.copy2(aud_path, out_dir / audio_name)
        if duration <= 0:
            try:
                duration = float(aud.get("duration_sec") or 0)
            except (TypeError, ValueError):
                duration = 0.0
        if duration <= 0:
            duration = 3.0
        durations.append(round(duration, 3))

        if audio_name:
            audio_fragments.append(
                f'<audio class="narration" src="{audio_name}" preload="auto"></audio>'
            )
        else:
            # Keep index alignment with scenes even when audio is unavailable.
            audio_fragments.append('<audio class="narration" preload="auto"></audio>')

    safe_lang = re.sub(r"[^A-Za-z0-9-]", "", str(lang)) or "en"
    content = (
        HTML_TEMPLATE
        .replace("__TITLE__", html.escape(title or "StorytellerZ"))
        .replace("__LANG__", safe_lang)
        .replace("__SCENES__", "\n".join(scene_fragments))
        .replace("__AUDIO__", "\n".join(audio_fragments))
        .replace("__DURATIONS__", json.dumps(durations))
        .replace("__TOTAL__", str(total))
    )
    out_path = out_dir / "index.html"
    out_path.write_text(content, encoding="utf-8")
    return out_path
