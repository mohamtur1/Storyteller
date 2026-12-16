"""StorytellerZ launcher — `python -m storytellerz` and you're live."""
import uvicorn

from .config import settings
from .main import app

if __name__ == "__main__":
    print(f"\n🇿 StorytellerZ is live at http://{settings.host}:{settings.port}")
    print("   Open it on your phone (same Wi-Fi) or computer.")
    print("   Projects folder:", settings.projects_dir, "\n")
    uvicorn.run(app, host=settings.host, port=settings.port)
