"""Stage D — Narration. Edge-TTS (free) → gTTS → Piper (if installed) → silent audio.

Network engines are hard-timed-out so this stage can never hang: on timeout or
failure the scene falls back to silence, and the HTML export then *reads the
script out loud* in the browser (Web Speech API) instead.

Also hosts ``probe_duration`` — a pure-Python audio duration reader used by the
subtitles and HTML-export stages. No FFmpeg anywhere in this module.
"""
from __future__ import annotations

import asyncio
import subprocess
import wave
from pathlib import Path

from .config import settings

# Piper voices: place .onnx files in voices/ and set PIPER_VOICES="path1,path2"
import os
PIPER_VOICES = [v.strip() for v in os.getenv("PIPER_VOICES", "").split(",") if v.strip()]

# Hard caps for the network engines — a blocked endpoint must fail over
# (or go silent) instead of stalling the pipeline forever.
EDGE_TIMEOUT = float(os.getenv("TTS_EDGE_TIMEOUT", "15"))
GTTS_TIMEOUT = float(os.getenv("TTS_GTTS_TIMEOUT", "20"))


def _silent_audio(dest: Path, seconds: float) -> Path:
    """Last-resort: timed silence (pure-Python WAV) so timing and subtitles still work."""
    actual = dest.with_suffix(".wav")
    actual.parent.mkdir(parents=True, exist_ok=True)
    rate = 8000  # 16-bit mono → 16 KB/s, tiny even for long scenes
    frames = int(max(1.0, seconds) * rate)
    with wave.open(str(actual), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * frames)
    return actual


async def _edge(text: str, voice: str, dest: Path) -> bool:
    try:
        import edge_tts
        await asyncio.wait_for(edge_tts.Communicate(text, voice).save(str(dest)),
                               timeout=EDGE_TIMEOUT)
        return dest.exists() and dest.stat().st_size > 1000
    except Exception:
        return False


def _gtts(text: str, lang: str, dest: Path) -> bool:
    try:
        from gtts import gTTS
        gTTS(text=text, lang=lang, timeout=GTTS_TIMEOUT).save(str(dest))
        return dest.exists() and dest.stat().st_size > 500
    except Exception:
        return False


def _piper(text: str, model: str, dest: Path) -> bool:
    try:
        proc = subprocess.run(["piper", "--model", model, "--output_file", str(dest)],
                              input=text.encode(), capture_output=True, timeout=120)
        return proc.returncode == 0 and dest.exists() and dest.stat().st_size > 1000
    except Exception:
        return False


def synthesize_scene(text: str, dest: Path, voice_key: str = "en-female", language: str = "en") -> dict:
    """Synthesize one scene. Returns {path, engine, duration_sec_estimate}."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    engine = "silent"
    # 1. Piper (offline, best quality if installed)
    for model in PIPER_VOICES:
        if _piper(text, model, dest):
            engine = "piper"
            break
    # 2. Edge-TTS (free, natural, no key)
    if engine == "silent":
        voice = settings.voices.get(voice_key, "en-US-AriaNeural")
        if asyncio.run(_edge(text, voice, dest)):
            engine = "edge-tts"
    # 3. gTTS
    if engine == "silent" and _gtts(text, language, dest):
        engine = "gtts"
    # 4. Silence fallback (never crash the pipeline)
    if engine == "silent":
        est = max(3, len(text.split()) / 2.5)
        dest = _silent_audio(dest, est)
    # Estimate duration from file size if possible, else word count
    est = max(3, len(text.split()) / 2.5)
    return {"path": str(dest), "engine": engine, "duration_sec": est, "text": text}


def synthesize_all(scenes: list[dict], dest_dir: Path, voice_key: str, language: str) -> list[dict]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for i, s in enumerate(scenes):
        out.append(synthesize_scene(s["narration"], dest_dir / f"scene_{i + 1:02d}.mp3", voice_key, language))
    return out


# --- Pure-Python duration probing (no ffprobe / no ffmpeg) -------------------

_BITRATES = {
    # (mpeg, layer) -> kbps table, index 1..14 (index 0 = free format, 15 = invalid)
    (1, 1): [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448],
    (1, 2): [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
    (1, 3): [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
    (2, 1): [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256],
    (2, 2): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
    (2, 3): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
}
_SAMPLERATES = {1: [44100, 48000, 32000], 2: [22050, 24000, 16000], 25: [11025, 12000, 8000]}


def _mp3_duration(data: bytes) -> float | None:
    """Scan MP3 frames and sum their durations. Returns None if nothing parses."""
    i = 0
    if data[:3] == b"ID3" and len(data) > 10:
        size = ((data[6] & 0x7F) << 21) | ((data[7] & 0x7F) << 14) | \
               ((data[8] & 0x7F) << 7) | (data[9] & 0x7F)
        i = 10 + size + (10 if data[5] & 0x10 else 0)
    dur = 0.0
    frames = 0
    n = len(data)
    while i + 4 <= n:
        if data[i] != 0xFF or (data[i + 1] & 0xE0) != 0xE0:
            i += 1
            continue
        b1, b2, b3 = data[i + 1], data[i + 2], data[i + 3]
        ver_bits = (b1 >> 3) & 0x03
        layer_bits = (b1 >> 1) & 0x03
        if ver_bits == 1 or layer_bits == 0:
            i += 1
            continue
        mpeg = {3: 1, 2: 2, 0: 25}[ver_bits]
        layer = {1: 3, 2: 2, 3: 1}[layer_bits]
        br_idx = (b2 >> 4) & 0x0F
        sr_idx = (b2 >> 2) & 0x03
        if br_idx in (0, 15) or sr_idx == 3:
            i += 1
            continue
        br = _BITRATES[(1 if mpeg == 1 else 2, layer)][br_idx]
        sr = _SAMPLERATES[mpeg][sr_idx]
        pad = (b3 >> 1) & 0x01
        if layer == 1:
            flen = ((12 * br * 1000) // sr + pad) * 4
            spf = 384
        elif layer == 2:
            flen = (144 * br * 1000) // sr + pad
            spf = 1152
        elif mpeg == 1:
            flen = (144 * br * 1000) // sr + pad
            spf = 1152
        else:
            flen = (72 * br * 1000) // sr + pad
            spf = 576
        if flen <= 4 or i + flen > n:
            break
        dur += spf / sr
        frames += 1
        i += flen
    return dur if frames else None


def _wav_duration(data: bytes) -> float | None:
    """Parse a RIFF/WAVE header. Returns None if it isn't a usable WAV."""
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    i = 12
    byte_rate = 0
    data_size = 0
    while i + 8 <= len(data):
        cid = data[i:i + 4]
        csz = int.from_bytes(data[i + 4:i + 8], "little")
        body = i + 8
        if cid == b"fmt " and csz >= 16 and body + 12 <= len(data):
            byte_rate = int.from_bytes(data[body + 8:body + 12], "little")
        elif cid == b"data":
            data_size = min(csz, len(data) - body) if csz else len(data) - body
        i = body + csz + (csz & 1)
    if byte_rate > 0 and data_size > 0:
        return data_size / byte_rate
    return None


def probe_duration(path: Path | str) -> float:
    """Duration of an audio file in seconds — pure Python (MP3 or WAV).

    Missing/empty/unparseable files fall back to a size-based estimate so the
    subtitles and HTML export always get a usable positive duration.
    """
    p = Path(path)
    try:
        if not p.is_file() or p.stat().st_size == 0:
            return 3.0
        data = p.read_bytes()
    except OSError:
        return 3.0
    dur = None
    if data[:4] == b"RIFF":
        dur = _wav_duration(data)
    elif data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        dur = _mp3_duration(data)
    else:
        dur = _mp3_duration(data) or _wav_duration(data)
    if dur and dur > 0:
        return dur
    # Fallback: ~48 kbps CBR (the Edge-TTS default)
    return max(3.0, p.stat().st_size / 6000.0)
