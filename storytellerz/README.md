# StorytellerZ — renderer-free YouTube studio

A brand-new, self-contained app: the full StorytellerZ pipeline with **no video
renderer at all** — no Playwright, no Chromium, no FFmpeg, no MoviePy. Instead
of producing an MP4, every project ends with a **playable HTML export** you
open in a browser, press **Start**, and record your screen to make the video.

```
Topic → Research → Script → Images → Narration → Subtitles → HTML export → Thumbnail → Metadata → Record → YouTube
```

## What's inside

```
storytellerz/
├── __main__.py      # python -m storytellerz launcher
├── config.py        # settings / env (projects live in projects_storytellerz/)
├── store.py         # project state + resume-safe stages
├── research.py      # Stage A — Wikipedia + DuckDuckGo
├── script.py        # Stage B — script + scene breakdown
├── images.py        # Stage C — Openverse/Pexels + gradient fallback
├── tts.py           # Stage D — Edge-TTS/gTTS/Piper + duration probing
├── subtitles.py     # Stage E1 — .srt sidecar (pure Python)
├── html_video.py    # Stage E2 — playable 1920×1080 HTML export
├── thumbnail.py     # Stage F — 1280×720 thumbnail
├── metadata.py      # Stage G — title/description/tags
├── pipeline.py      # orchestrator (skips completed stages)
├── main.py          # FastAPI + REST API
├── youtube.py       # YouTube upload (legacy MP4s) + manual package
├── drive.py         # Google Drive archiving (StorytellerZ/Projects)
├── static/          # mobile-first phone UI
├── tests/           # verification suite
└── requirements.txt
```

## Run it

From the repository root (deps come from the repo's `requirements.txt`):

```bash
pip install -r requirements.txt
python -m storytellerz
# open http://localhost:8000 (or the printed URL on your phone)
```

- **Projects** are stored in `projects_storytellerz/` — separate from the
  original Storyteller app's `projects/`.
- **YouTube login** (optional): `python -m storytellerz.youtube_auth` — shares
  `credentials.json` / `token.json` with the main app if you already set it up.
- **Drive archive** (Colab): `MyDrive/StorytellerZ/Projects/`.

## Run it in Colab

Open **`notebooks/StorytellerZ_Colab.ipynb`** in Google Colab and run all cells — it
mounts your Drive (projects archive to `MyDrive/StorytellerZ/Projects/`), installs the
repo, verifies narration and images, and gives you a public phone-friendly link. Same
flow as the original app: type a topic, open the HTML export, press Start, record your
screen.

## The HTML export

Each finished project contains:

```
projects_storytellerz/<id>/
├── HTML/index.html      # open this, press Start, record your screen
├── HTML/scene_0.jpg     # every asset the page references, beside it
├── HTML/narration_0.mp3
├── Subtitles/captions.srt
├── Thumbnail/thumbnail.jpg
└── Metadata/…
```

Everything uses relative paths, so `HTML/index.html` works straight from
`file://` — no server, no localhost.

## Tests

```bash
pytest storytellerz/tests -q
```

The suite verifies the export layout, relative paths, resume-safe stages, the
absence of any rendering/recording code, and StorytellerZ branding.

## License

MIT — same as the rest of the repository.
