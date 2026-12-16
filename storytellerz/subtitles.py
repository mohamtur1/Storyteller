"""Stage E1 — Subtitles: the ``Subtitles/captions.srt`` sidecar.

Pure Python — no FFmpeg. The .srt is a sidecar for YouTube upload; captions are
shown as HTML overlays in the exported player and are never burned into
anything (there is no video-rendering step in this app).
"""
from __future__ import annotations

import textwrap
from pathlib import Path


def build_srt(scenes: list[dict], audio_durations: list[float], dest: Path) -> Path:
    """Write an .srt timed by the given per-scene audio durations (seconds)."""
    def ts(sec: float) -> str:
        h, rem = divmod(int(sec), 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d},{int((sec - int(sec)) * 1000):03d}"

    t = 0.0
    lines = []
    for i, (scene, dur) in enumerate(zip(scenes, audio_durations)):
        text = " ".join(str(scene.get("narration", "")).split())
        wrapped = "\n".join(textwrap.wrap(text, width=42)) or text
        dur = max(0.0, float(dur))
        lines.append(f"{i + 1}\n{ts(t)} --> {ts(t + dur)}\n{wrapped}\n")
        t += dur
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(lines), encoding="utf-8")
    return dest
