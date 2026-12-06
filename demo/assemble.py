"""Mix narration + the live recording into demo/out/policy_vault_voice_demo.mp4.

Run after demo/voice.py and demo/record.py:   python demo/assemble.py
Nothing is sped up or cut except the blank page before the title card, so the latency you see is real.
"""
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = Path(os.environ.get("DEMO_OUT", HERE / "out"))
RATE = 48000
NARRATION_GAIN = 0.9
LIVE_GAIN = 1.0


def load(path):
    with wave.open(str(path)) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32)
        rate = w.getframerate()
    if rate != RATE:
        x = np.arange(int(len(pcm) * RATE / rate)) * rate / RATE
        pcm = np.interp(x, np.arange(len(pcm)), pcm).astype(np.float32)
    return pcm


def main():
    tl = json.loads((OUT / "timeline.json").read_text())
    track = load(OUT / "live.wav") * LIVE_GAIN
    track = np.pad(track, (0, max(0, int((tl["end"] + 2) * RATE) - len(track))))
    for e in tl["events"]:
        clip = load(OUT / "audio" / f"{e['key']}.wav") * NARRATION_GAIN
        at = int(e["start"] * RATE)
        seg = track[at:at + len(clip)]
        seg += clip[:len(seg)]
    peak = np.abs(track).max() or 1
    if peak > 32000:
        track *= 32000 / peak
    start, end = tl["lead_in"], tl["end"]
    track = track[int(start * RATE):int(end * RATE)]
    mix = OUT / "mix.wav"
    with wave.open(str(mix), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes(track.astype(np.int16).tobytes())

    out = OUT / "policy_vault_voice_demo.mp4"
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
           "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(OUT / "video" / "screen.mp4"), "-i", str(mix),
           "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p",
           "-r", "30", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-shortest", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr)
    total = end - start
    m, s = divmod(round(total), 60)
    print(f"Wrote {out}  ({m}:{s:02d})")
    if total > 120:
        print("  Note: over 2 minutes. Drop a scene (record.py --scenes ...) or shorten lines in demo/script.py.")


if __name__ == "__main__":
    main()
