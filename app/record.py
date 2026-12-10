"""Real-time Playwright recording followed by a single narration mux."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from playwright.sync_api import sync_playwright


def record_html(html_path: Path, narration_mp3: Path, out_dir: Path,
                duration_s: float, size: tuple[int, int] = (1920, 1080)) -> Path:
    """Record the page in real time, then mux its video with the original audio."""
    html_path = Path(html_path).resolve()
    narration_mp3 = Path(narration_mp3).resolve()
    out_dir = Path(out_dir)
    if not html_path.is_file() or not narration_mp3.is_file():
        raise FileNotFoundError("HTML or narration file is missing")
    if duration_s <= 0:
        raise ValueError("duration_s must be positive")
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = out_dir / "_raw"
    shutil.rmtree(raw_dir, ignore_errors=True)
    raw_dir.mkdir()
    webm = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=[
                "--autoplay-policy=no-user-gesture-required",
                "--disable-dev-shm-usage",
                "--no-sandbox",
            ])
            try:
                context = browser.new_context(
                    viewport={"width": size[0], "height": size[1]},
                    record_video_dir=str(raw_dir),
                    record_video_size={"width": size[0], "height": size[1]},
                )
                page = context.new_page()
                page.goto(html_path.as_uri(), wait_until="load")
                page.wait_for_timeout(int(duration_s * 1000) + 1500)
                webm = Path(page.video.path())
                context.close()
            finally:
                browser.close()
        final = out_dir / "video.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-i", str(webm), "-i", str(narration_mp3),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-shortest", str(final),
        ], check=True, capture_output=True, text=True)
        return final
    finally:
        shutil.rmtree(raw_dir, ignore_errors=True)
