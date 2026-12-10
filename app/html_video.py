"""Build HTML page for video rendering — one page, all scenes, auto-advancing.

The browser renders the storybook; Playwright records the screen.
This replaces the slow per-clip FFmpeg filter graph with a single real-time recording.
"""
from __future__ import annotations

import subprocess
from pathlib import Path


def build_html(scenes: list[dict], durations: list[float], out_path: Path,
               width: int = 1280, height: int = 720) -> Path:
    """
    Build a self-contained HTML page that shows scenes one at a time
    with captions, while narration.mp3 plays.

    scenes:      list of dicts, each with 'image' (abs path) and 'caption' (str)
    durations:   list of seconds per scene (from ffprobe on each TTS chunk)
    out_path:    where to write index.html
    width/height: video dimensions (1280x720 for 16:9, 720x1280 for 9:16)
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Copy images into the render folder with sequential names
    import shutil
    render_dir = out_path.parent
    for i, scene in enumerate(scenes):
        img_path = scene["image"] if isinstance(scene, dict) else str(scene)
        dest = render_dir / f"scene_{i}.jpg"
        try:
            if not dest.exists() and Path(img_path).exists():
                shutil.copy2(img_path, dest)
        except Exception:
            pass  # Image will be missing from video, but page still builds

    # Build scenes HTML
    scenes_html = []
    for i, scene in enumerate(scenes):
        cap = scene.get("caption", scene.get("narration", "")) if isinstance(scene, dict) else str(scene)
        # Escape for HTML
        safe_cap = cap.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        scenes_html.append(
            f'<div class="scene" id="scene_{i}">'
            f'<img src="scene_{i}.jpg">'
            f'<div class="caption">{safe_cap}</div>'
            f'</div>'
        )

    durations_js = "[" + ", ".join(f"{d:.3f}" for d in durations) + "]"

    caption_size = max(24, min(width, height) // 14)

    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
  html,body {{ margin:0; width:{width}px; height:{height}px; overflow:hidden; background:#000; font-family:sans-serif; }}
  .scene {{ position:absolute; inset:0; opacity:0; transition:opacity 0.6s ease; }}
  .scene.active {{ opacity:1; }}
  .scene img {{ width:100%; height:100%; object-fit:cover; }}
  .caption {{
    position:absolute; bottom:60px; left:40px; right:40px;
    color:#fff; font-size:{caption_size}px; line-height:1.3; text-align:center;
    text-shadow:0 2px 12px rgba(0,0,0,.95); padding:20px;
    background:rgba(0,0,0,.45); border-radius:16px;
  }}
</style></head><body>
{''.join(scenes_html)}
<audio id="narration" src="narration.mp3" preload="auto"></audio>
<script>
  const durations = {durations_js};
  const scenes = document.querySelectorAll('.scene');
  let i = 0;
  function playNext() {{
    if (i >= scenes.length) return;
    scenes.forEach(s => {{ s.classList.remove('active'); }});
    scenes[i].classList.add('active');
    setTimeout(() => {{ i++; playNext(); }}, durations[i] * 1000);
  }}
  window.addEventListener('load', () => {{
    const audio = document.getElementById('narration');
    audio.play().catch(() => {{}});
    playNext();
  }});
</script></body></html>"""

    out_path.write_text(html, encoding="utf-8")
    return out_path


def combine_audio(audio_paths: list[Path], dest: Path, ff: str) -> Path:
    """Concatenate multiple MP3 files into one narration.mp3 using FFmpeg."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    concat_list = dest.parent / "_audio_concat.txt"
    concat_list.write_text(
        "".join(f"file '{p}'\n" for p in audio_paths),
        encoding="utf-8",
    )
    subprocess_cmd = [
        ff, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-c", "copy", str(dest),
    ]
    import subprocess
    subprocess.run(subprocess_cmd, capture_output=True, text=True, timeout=120)
    return dest
