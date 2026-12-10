"""Create the single-page scene timeline used by the Playwright renderer."""
from __future__ import annotations

import html
import json
import shutil
from pathlib import Path

HTML_TEMPLATE = """<!doctype html>
<html><head><meta charset="utf-8"><style>
  html,body {{ margin:0; width:1920px; height:1080px; overflow:hidden; background:#000; font-family:sans-serif; }}
  .scene {{ position:absolute; inset:0; opacity:0; transition:opacity .6s ease; }}
  .scene.active {{ opacity:1; }}
  .scene img {{ width:100%; height:100%; object-fit:cover; }}
  .caption {{
    position:absolute; bottom:90px; left:60px; right:60px;
    color:#fff; font-size:52px; line-height:1.25; text-align:center;
    text-shadow:0 2px 12px rgba(0,0,0,.95); padding:24px;
    background:rgba(0,0,0,.45); border-radius:16px;
  }}
</style></head><body>
{scenes_html}
<audio id="narration" src="narration.mp3" preload="auto"></audio>
<script>
  const durations = {durations_js};
  const scenes = document.querySelectorAll('.scene');
  let i = 0;
  function playNext() {{
    if (i >= scenes.length) return;
    scenes.forEach(s => s.classList.remove('active'));
    scenes[i].classList.add('active');
    setTimeout(() => {{ i++; playNext(); }}, durations[i] * 1000);
  }}
  window.addEventListener('load', () => {{
    document.getElementById('narration').play();
    playNext();
  }});
</script></body></html>"""


def build_html(scenes: list[tuple[str | Path, str]], durations: list[float],
               out_path: Path, narration_filename: str = "narration.mp3") -> Path:
    """Write the HTML and copy images beside it for reliable ``file://`` loading."""
    if not scenes or len(scenes) != len(durations):
        raise ValueError("scenes and durations must have the same non-zero length")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fragments = []
    for idx, (image_path, caption) in enumerate(scenes):
        source = Path(image_path).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        suffix = source.suffix or ".jpg"
        target_name = f"scene_{idx}{suffix}"
        shutil.copy2(source, out_path.parent / target_name)
        fragments.append(
            f'<div class="scene"><img src="{target_name}" alt="">'
            f'<div class="caption">{html.escape(str(caption))}</div></div>'
        )
    duration_values = [float(d) for d in durations]
    if any(d <= 0 for d in duration_values):
        raise ValueError("scene durations must be positive")
    content = HTML_TEMPLATE.format(
        scenes_html="\n".join(fragments),
        durations_js=json.dumps(duration_values),
    )
    # Keep this parameter explicit while the page intentionally uses a local relative URL.
    if Path(narration_filename).name != narration_filename:
        raise ValueError("narration_filename must be a filename in the render directory")
    out_path.write_text(content, encoding="utf-8")
    return out_path
