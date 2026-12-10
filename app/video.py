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
import textwrap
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
             dest: Path, w: int = 1280, h: int = 720) -> Path:
    """Build MP4 via HTML + Playwright recording.

    1. Combine all per-scene MP3s into one narration.mp3
    2. Build HTML page showing scenes with captions
    3. Playwright records the viewport in real-time
    4. FFmpeg muxes recording + narration into final MP4

    The .srt file (if provided) is kept as a sidecar for YouTube upload;
    captions are already rendered as HTML text in the video.
    """
    ff = _ffmpeg()
    dest.parent.mkdir(parents=True, exist_ok=True)
    render_dir = dest.parent / "_render"
    render_dir.mkdir(exist_ok=True)

    # --- Get audio durations ---
    durations = [_probe_duration(Path(a["path"]), ff) for a in audios]
    total_dur = sum(durations)

    # --- Combine all audio into one narration.mp3 ---
    audio_paths = [Path(a["path"]) for a in audios]
    combined_audio = render_dir / "narration.mp3"
    html_mod.combine_audio(audio_paths, combined_audio, ff)

    # --- Build HTML page ---
    # Prepare scenes with image paths and captions
    html_scenes = []
    for i, img in enumerate(images):
        img_path = img["path"] if isinstance(img, dict) else str(img)
        caption = ""
        if i < len(audios):
            caption = audios[i].get("text", "") if isinstance(audios[i], dict) else ""
        html_scenes.append({"image": img_path, "caption": caption})

    html_path = render_dir / "index.html"
    html_mod.build_html(html_scenes, durations, html_path, width=w, height=h)

    # --- Record with Playwright ---
    try:
        final = record_mod.record_html(
            html_path=html_path,
            narration_mp3=combined_audio,
            out_dir=dest.parent,
            duration_s=total_dur,
            size=(w, h),
        )
    except Exception as e:
        # Fallback: old FFmpeg filter_complex method if Playwright unavailable
        print(f"⚠️  Playwright recording failed ({e}), using FFmpeg fallback")
        return _assemble_ffmpeg(images, audios, srt_path, dest, w, h, ff, durations)

    # Copy final to expected location if needed
    if final != dest:
        import shutil as _sh
        _sh.copy2(final, dest)

    return dest


def _assemble_ffmpeg(images: list[dict], audios: list[dict], srt_path: Path | None,
                     dest: Path, w: int, h: int, ff: str, durations: list[float]) -> Path:
    """Fallback: original single-pass FFmpeg filter_complex assembly."""
    dest.parent.mkdir(parents=True, exist_ok=True)

    n = len(images)
    inputs = []
    filter_parts = []

    for i, (img, aud, dur) in enumerate(zip(images, audios, durations)):
        img_path = img["path"] if isinstance(img, dict) else str(img)
        aud_path = aud["path"] if isinstance(aud, dict) else str(aud)
        inputs.extend(["-loop", "1", "-i", img_path, "-i", aud_path])
        filter_parts.append(
            f"[{i*2}:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},format=yuv420p,trim=duration={dur:.3f},setpts=PTS-STARTPTS[v{i}];"
        )
        filter_parts.append(
            f"[{i*2+1}:a]atrim=duration={dur:.3f},asetpts=PTS-STARTPTS,"
            f"aformat=sample_rates=44100:channel_layouts=stereo[a{i}];"
        )

    streams = []
    for i in range(n):
        streams.append(f"[v{i}]")
        streams.append(f"[a{i}]")
    filter_complex = "".join(filter_parts) + "".join(streams) + f"concat=n={n}:v=1:a=1[outv][outa]"

    cmd = [
        ff, "-y", *inputs,
        "-filter_complex", filter_complex,
        "-map", "[outv]", "-map", "[outa]",
        "-c:v", "libx264", "-preset", "ultrafast",
        "-c:a", "aac", "-b:a", "64k",
        "-t", f"{sum(durations):.2f}",
        str(dest),
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=600)

    # Burn subtitles in second pass if needed
    if srt_path and srt_path.exists() and dest.exists():
        tmp2 = dest.parent / "_subs"
        tmp2.mkdir(exist_ok=True)
        subbed = tmp2 / "subbed.mp4"
        srt_esc = str(srt_path).replace(":", "\\:").replace("'", "\\'")
        vf_sub = f"subtitles='{srt_esc}':force_style='Fontsize=20,PrimaryColour=&HFFFFFF,OutlineColour=&H80000000,BorderStyle=1,Outline=2,Alignment=2,MarginV=40'"
        r2 = subprocess.run([ff, "-y", "-i", str(dest), "-vf", vf_sub,
                             "-c:a", "copy", str(subbed)],
                            capture_output=True, text=True, timeout=600)
        if r2.returncode == 0 and subbed.exists():
            subbed.replace(dest)

    return dest
