"""Stage E — Video assembly via HTML + Playwright recording.

Replaces the slow per-clip FFmpeg filter graph with a browser-based render:
1. Build an HTML page that shows scenes one at a time with captions
2. Playwright records the screen in real-time as WebM
3. FFmpeg muxes the recording with the original narration audio

~5-7x faster than the old 9-pass filter graph on slow machines (Colab free tier).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from . import html_video as html_mod
from . import record as record_mod


def _ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        p = shutil.which("ffmpeg")
        if not p:
            raise RuntimeError("ffmpeg not found. Run: pip install imageio-ffmpeg")
        return p


def _probe_duration(path: Path, ff: str) -> float:
    """Get audio duration via ffprobe if available, else estimate from file size."""
    probe = shutil.which("ffprobe")
    if probe:
        try:
            r = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration",
                                "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                               capture_output=True, text=True, timeout=15)
            return max(2.0, float(r.stdout.strip()))
        except Exception:
            pass
    try:
        return max(3.0, path.stat().st_size / 16000)
    except Exception:
        return 5.0


def build_srt(scenes: list[dict], audio_durations: list[float], dest: Path) -> Path:
    """Build .srt subtitle file (sidecar for YouTube upload; not burned into video)."""
    def ts(sec: float) -> str:
        h, rem = divmod(int(sec), 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d},{int((sec - int(sec)) * 1000):03d}"

    t = 0.0
    lines = []
    for i, (scene, dur) in enumerate(zip(scenes, audio_durations)):
        text = " ".join(scene["narration"].split())
        wrapped = "\n".join(textwrap.wrap(text, width=42)) or text
        lines.append(f"{i + 1}\n{ts(t)} --> {ts(t + dur)}\n{wrapped}\n")
        t += dur
    dest.write_text("\n".join(lines), encoding="utf-8")
    return dest


def assemble(images: list[dict], audios: list[dict], srt_path: Path | None,
             dest: Path, w: int = 1920, h: int = 1080) -> Path:
    """Build one HTML timeline, record it once, and mux the source narration.

    ``srt_path`` is retained for interface compatibility; subtitles remain a
    sidecar and are never burned into the video.
    """
    if not images or not audios:
        raise ValueError("At least one image and narration segment are required")
    dest = Path(dest)
    render_dir = dest.parent / "render"
    render_dir.mkdir(parents=True, exist_ok=True)
    durations = [_probe_duration(Path(a["path"]), _ffmpeg()) for a in audios]

    ff = _ffmpeg()
    audio_paths = [Path(a["path"]).resolve() for a in audios]
    narration = render_dir / "narration.mp3"
    if len(audio_paths) == 1:
        shutil.copy2(audio_paths[0], narration)
    else:
        concat_list = render_dir / "_audio_concat.txt"
        # ffmpeg concat demuxer requires single-quote escaping for file paths.
        concat_list.write_text("".join(
            "file '" + str(p).replace("'", "'\\''") + "'\n" for p in audio_paths
        ), encoding="utf-8")
        subprocess.run([ff, "-y", "-f", "concat", "-safe", "0", "-i",
                        str(concat_list), "-c", "copy", str(narration)],
                       check=True, capture_output=True, text=True, timeout=300)
        concat_list.unlink(missing_ok=True)

    html_scenes = []
    for i, image in enumerate(images):
        image_path = image["path"] if isinstance(image, dict) else image
        caption = audios[i].get("text", "") if i < len(audios) else ""
        html_scenes.append((Path(image_path), caption))
    html_path = html_mod.build_html(html_scenes, durations, render_dir / "index.html")
    final = record_mod.record_html(html_path, narration, dest.parent,
                                   sum(durations), size=(1920, 1080))
    if final.resolve() != dest.resolve():
        shutil.copy2(final, dest)
        final.unlink(missing_ok=True)
    return dest
