"""Record HTML page with Playwright and mux with original audio.

Launches a headless Chromium, loads the storybook HTML, records the
viewport in real-time as WebM, then muxes with the original narration
MP3 using FFmpeg. No audio is captured by Playwright — we glue the
original narration back on afterward so sync is perfect.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from playwright.sync_api import sync_playwright


def record_html(html_path: Path, narration_mp3: Path, out_dir: Path,
                duration_s: float, size=(1280, 720)) -> Path:
    """Record HTML viewport with Playwright, mux with narration audio.

    Returns the path to the final MP4 file.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = out_dir / "_raw"
    raw_dir.mkdir(exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(args=[
            "--autoplay-policy=no-user-gesture-required",
            "--disable-dev-shm-usage",
            "--no-sandbox",
        ])
        ctx = browser.new_context(
            viewport={"width": size[0], "height": size[1]},
            record_video_dir=str(raw_dir),
            record_video_size={"width": size[0], "height": size[1]},
        )
        page = ctx.new_page()
        page.goto(html_path.absolute().as_uri())
        page.wait_for_load_state("networkidle")
        # Record for the full duration + small buffer
        page.wait_for_timeout(int(duration_s * 1000) + 1500)

        video_path = page.video.path()
        ctx.close()
        browser.close()

    webm = Path(video_path)

    # Mux recorded video (no audio) with original narration MP3
    final = out_dir / "video.mp4"
    subprocess.run([
        "ffmpeg", "-y",
        "-i", str(webm),
        "-i", str(narration_mp3),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-shortest",
        str(final),
    ], capture_output=True, text=True, check=True)

    # Cleanup
    shutil.rmtree(raw_dir, ignore_errors=True)
    webm.unlink(missing_ok=True)
    return final
