"""Make the audio clips for the demo with Google Cloud Text-to-Speech.

  python demo/voice.py                 narration (Indian English, female) + worker lines (Hindi, Tamil, English)
  python demo/voice.py --list hi-IN    show voices for a language
  python demo/voice.py --silent        no API: silent clips timed by word count (dry run)
  python demo/voice.py --noise C:\\path\\Factory1.mp3 --snr 15    mix factory noise into the worker lines

Your own recording wins: demo/clips/<key>.wav|.m4a|.aac|.mp3 is used instead of a synthetic voice.
Needs once:  gcloud services enable texttospeech.googleapis.com
Writes demo/out/audio/<key>.wav and durations.json; unchanged lines are not re-synthesised.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from script import NARRATION, WORKER  # noqa: E402

OUT = Path(os.environ.get("DEMO_OUT", HERE / "out")) / "audio"
CLIPS = HERE / "clips"
RATE = 24000
NARRATOR = ("en-IN", "FEMALE", 0)
SPEAKERS = {"ravi": "MALE", "murugan": "MALE", "priya": "FEMALE"}
PRIYA_INDEX = 1   # a different female voice from the narrator


def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def tts_client():
    from dotenv import load_dotenv
    from google.api_core.client_options import ClientOptions
    from google.cloud import texttospeech
    load_dotenv(HERE.parent / ".env")
    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    return texttospeech, texttospeech.TextToSpeechClient(client_options=ClientOptions(quota_project_id=project))


def pick_voice(tts, client, lang, gender, index=0, cache={}):
    """Best available voice for a language and gender: Chirp3-HD > Neural2 > Wavenet > Standard."""
    if lang not in cache:
        cache[lang] = client.list_voices(language_code=lang).voices
    rank = lambda n: next((i for i, t in enumerate(["Chirp3-HD", "Neural2", "Wavenet", "Standard"]) if t in n), 9)
    voices = sorted((v for v in cache[lang] if tts.SsmlVoiceGender(v.ssml_gender).name == gender
                     and lang in v.language_codes), key=lambda v: (rank(v.name), v.name))
    if not voices:
        sys.exit(f"No {gender} voice for {lang}")
    return voices[min(index, len(voices) - 1)].name


def read_wav(path):
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32), w.getframerate()


def write_wav(path, samples):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes(np.clip(samples, -32768, 32767).astype(np.int16).tobytes())


def decode(path):
    raw = subprocess.run([ffmpeg(), "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32)


def add_noise(speech, noise, snr_db):
    n = np.tile(noise, int(np.ceil(len(speech) / len(noise))))[:len(speech)]
    ps, pn = np.mean(speech ** 2) + 1e-9, np.mean(n ** 2) + 1e-9
    return speech + n * np.sqrt(ps / (pn * 10 ** (snr_db / 10)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", metavar="LANG")
    ap.add_argument("--silent", action="store_true")
    ap.add_argument("--rate", type=float, default=1.0, help="narration speaking rate")
    ap.add_argument("--noise", help="noise file to mix into the worker lines")
    ap.add_argument("--snr", type=float, default=15, help="speech-to-noise ratio in dB for --noise")
    a = ap.parse_args()
    if a.list:
        tts, c = tts_client()
        for v in c.list_voices(language_code=a.list).voices:
            print(f"{v.name:<34} {tts.SsmlVoiceGender(v.ssml_gender).name}")
        return

    OUT.mkdir(parents=True, exist_ok=True)
    stamp_file = OUT / "stamps.json"
    stamps = json.loads(stamp_file.read_text()) if stamp_file.exists() else {}
    noise = decode(a.noise) if a.noise else None
    tts = client = None
    jobs = [(k, *NARRATOR, say, a.rate, False) for k, say, _ in NARRATION]
    jobs += [(k, lang, SPEAKERS[spk], PRIYA_INDEX if spk == "priya" else 0, say, 1.0, True)
             for k, lang, spk, say, _ in WORKER]
    durations = {}
    for key, lang, gender, idx, say, rate, is_worker in jobs:
        path = OUT / f"{key}.wav"
        own = next((p for p in CLIPS.glob(f"{key}.*")), None) if CLIPS.exists() else None
        noise_tag = f"{a.noise}|{a.snr}" if (is_worker and noise is not None) else ""
        stamp = hashlib.sha1(f"{lang}|{gender}|{idx}|{rate}|{a.silent}|{say}|{own and own.stat().st_mtime}|{noise_tag}"
                             .encode()).hexdigest()
        if not (path.exists() and stamps.get(key) == stamp):
            if own:
                samples = decode(own)
                src = f"your recording {own.name}"
            elif a.silent:
                samples = np.zeros(int(len(say.split()) / 2.4 * RATE) + RATE // 2, np.float32)
                src = "silent"
            else:
                if client is None:
                    tts, client = tts_client()
                voice = pick_voice(tts, client, lang, gender, idx)
                audio = client.synthesize_speech(
                    input=tts.SynthesisInput(text=say),
                    voice=tts.VoiceSelectionParams(language_code=lang, name=voice),
                    audio_config=tts.AudioConfig(audio_encoding=tts.AudioEncoding.LINEAR16,
                                                 sample_rate_hertz=RATE, speaking_rate=rate)).audio_content
                tmp = OUT / f"{key}.tmp.wav"
                tmp.write_bytes(audio)
                samples, _ = read_wav(tmp)
                tmp.unlink()
                src = voice
            if is_worker and noise is not None and samples.any():
                samples = add_noise(samples, noise, a.snr)
            write_wav(path, samples)
            stamps[key] = stamp
            print(f"  {key:<12} {src}")
        with wave.open(str(path)) as w:
            durations[key] = round(w.getnframes() / w.getframerate(), 2)
    stamp_file.write_text(json.dumps(stamps, indent=1))
    (OUT / "durations.json").write_text(json.dumps(durations, indent=1))
    nar = sum(durations[k] for k, *_ in NARRATION)
    print(f"{len(durations)} clips ({nar:.0f}s narration) -> {OUT}")


if __name__ == "__main__":
    main()
