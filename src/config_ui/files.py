from __future__ import annotations

import re
from pathlib import Path

AUDIO_EXTENSIONS = {".mp3", ".wav", ".ogg"}

# For pack .zips: the whole file, one sound in it, and how many
MAX_PACK_BYTES = 200 * 1024 * 1024
MAX_SOUND_BYTES = 25 * 1024 * 1024
MAX_SOUNDS = 500


def safe_filename(name: str) -> str:
    name = Path(name).name
    stem, ext = Path(name).stem, Path(name).suffix.lower()
    stem = re.sub(r"[^\w\- ]+", "", stem).strip() or "clip"
    return f"{stem}{ext}"
