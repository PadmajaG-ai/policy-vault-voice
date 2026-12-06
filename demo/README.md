# Demo video (automatic)

Playwright drives the real app and records a sharp 1440p video with sound. The narration is Google
Cloud Text-to-Speech (Indian English); the workers' lines (Hindi, Tamil, English) are played into a
virtual microphone, so the app streams them to Gemini Live exactly like a real mic. **Every reply in the
video is live from Gemini**, and the latency on screen is real: nothing is sped up or cut.

```powershell
pip install -r demo/requirements-demo.txt
python -m playwright install chromium
gcloud services enable texttospeech.googleapis.com

python demo/voice.py                      # narration + worker clips (add --noise C:\path\Factory1.mp3 --snr 15 for factory noise)
Remove-Item data\runtime.json -ErrorAction SilentlyContinue   # clean start: PR-1001, NM-0231
uvicorn app.main:app --port 8080          # in a second terminal
python demo/record.py --show              # drives the app, records screen + sound (about 2 minutes)
python demo/assemble.py                   # -> demo/out/policy_vault_voice_demo.mp4
```

- Words: `demo/script.py`. Edit a line, re-run `voice.py` (only changed lines are re-made), then record + assemble.
- Your own voice wins: put `demo/clips/w_tank.m4a` (any key from script.py, any audio format) and re-run `voice.py`.
- Scenes: `record.py --scenes tank,permit,nearmiss,officer` (default). Add `recall` for the new-session scene
  that cites the approved report; it makes the video longer than 2 minutes.
- Gemini's answers differ run to run. If a take is weak, record again; each run takes about 2 minutes.
- Dry run without the TTS API: `python demo/voice.py --silent` (silent clips; Gemini will hear nothing useful).
