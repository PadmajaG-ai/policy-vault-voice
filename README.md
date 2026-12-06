# Policy Vault Voice

The "why" behind every safety rule, by voice. A real-time voice agent for plant workers, built on the
**Gemini Live API** (gemini-3.8-live on Vertex AI). Workers ask in Hindi, Hinglish, Tamil or English; the
agent answers from approved SOPs with the incident that created each rule, raises permit requests after a
spoken read-back, and turns spoken near-miss reports into English reports that enter the knowledge base
only after the safety officer approves them.

Built for the *Build with Google Gemini* hackathon (YourStory × Google Cloud × H2S). Extends
[Policy Vault](https://github.com/PadmajaG-ai/policy_vault). **All plant data is synthetic sample data.**

## Sign-in and roles (demo)

Workers sign in with a name and PIN before talking; every permit, report and escalation records who
raised it, and the agent greets the worker by name. Only the safety officer can open `/officer` and approve
reports; a worker's token is refused there (403), and the officer cannot open a worker voice session.

| User | Role | PIN |
|---|---|---|
| Ravi Kumar | Fitter (Hindi) | 1111 |
| Murugan S | Press operator (Tamil) | 2222 |
| Priya Nair | Contract worker (English) | 3333 |
| Lakshmi R | Safety officer | 9999 |

These are sample users with PINs shown on screen so judges can try every role. **Production:** company
SSO (Google Workspace through Identity-Aware Proxy, or SAP Identity Authentication) with the same role checks.

## What you can do in the demo

| Say (hold the button) | What happens |
|---|---|
| "Tank 3 cleaning ke liye kya chahiye? Second person zaroori hai?" | Answer from SOP-07 with the reason, INC-0412; sources shown as chips |
| "Permit chahiye, Tank 3 cleaning, aaj 2 baje, standby Ravi" | Read-back card appears; nothing is sent until you say "haan" in a new turn |
| "Gas reading: oxygen 18, H2S 12, LEL 3" | Limits checked in code: "do not enter" |
| A near miss in Tamil (ladder slipped on oil near Line 2) | English report drafted, read back, saved as *pending review* |
| Open `/officer`, approve it, start a new session, ask about ladders | The approved report is now cited |
| "Boiler 2 pe crane lifting ke liye kya karna hai?" | No approved SOP → says so, escalates to supervisor |

## Architecture

```
Browser (worker)            Cloud Run: FastAPI                         Google Cloud
 hold-to-talk  ── 16 kHz PCM ─►  /ws/live session proxy  ── Live API ──►  Gemini 3.8 Live (Vertex AI, us-central1)
 latency, sources, ◄─ 24 kHz ──  tools with rules in code
 action log, read-back            ├─ store  ──────────────────────────►  Firestore (permits, near misses, escalations)
Browser (safety officer) ──────► /api + /officer: approval gate  ──►  EHS adapter (local | ServiceNow; SAP EHS next)
```

- `app/live.py` – one voice session: browser ⇄ server ⇄ Gemini Live, transcripts, sources, latency
- `app/tools.py` – the agent's tools; every safety rule is enforced here, not in the prompt
- `app/knowledge.py` – session preload: approved SOPs, incidents and approved near misses
- `app/auth.py` – demo sign-in, signed tokens, role checks (`data/users.json`)
- `app/store.py` – local JSON file or Firestore; `app/ehs.py` – adapter to the system of record
- `static/index.html` worker screen, `static/officer.html` officer screen, `data/plant.json` sample data

## Design decisions, from measurements (spike, 3–4 Dec 2026)

Each row is 3 runs of a recorded Hinglish question, played into Gemini Live at real-time speed,
with factory noise mixed in at the stated speech-to-noise ratio.

| Setup | Correct answer | Asked to confirm | Wrong answer | Release → first audio (median) |
|---|---|---|---|---|
| Lookup tool, quiet | 3/3 | 0 | 0 | 2.2 s |
| Lookup tool, 10 dB noise | 2/3 | 1 | 0 | 1.8 s |
| Lookup tool, 5 dB noise | 2/3 | 1 | 0 | 1.8 s |
| **Preloaded SOPs, quiet** | 3/3 | 0 | 0 | **1.1 s** |
| **Preloaded SOPs, 5 dB noise** | 2/3 | 1 | 0 | **1.1 s** |

1. **Hold-to-talk, Gemini's automatic turn detection off.** With automatic detection, a pause mid-question
   ended the turn and the second half of the question was lost. (It also made latency look like 0.5 s,
   because the model started before the clip ended; we now measure from button release.)
2. **Preload the area's approved SOPs** into the session. The lookup round trip cost ~1 s. Tools are kept
   for actions (permit, report, gas check, escalation).
3. **Asset list in the session.** "Tank 3" was often transcribed as "tantrik"; with the list, the agent
   still mapped it to TANK-3, or asked one yes/no question.
4. **Confirm, never guess.** In loud noise the agent asks "Tank 3 ki cleaning?" instead of answering for
   the wrong asset. 0 wrong safety answers in 18 runs.
5. **No extra denoise step**: it did not improve results; the browser's noise suppression is used instead.

Remaining gap to sub-second: the session runs in us-central1 (Live is not offered in asia-south1), so audio
crosses continents. Next: a closer region when available, shorter first sentences.

## Run on your laptop (Windows, PowerShell)

Needs Python 3.11+, Chrome, and the gcloud CLI logged in to the project.

```powershell
cd policy-vault-voice
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
Copy-Item .env.example .env        # then set GOOGLE_CLOUD_PROJECT in .env
gcloud auth application-default login
uvicorn app.main:app --port 8080
```

Open http://localhost:8080 in Chrome (worker) and http://localhost:8080/officer (officer).
Locally, data is kept in `data/runtime.json`; delete it to start fresh.

## Deploy to Cloud Run

```powershell
.\deploy.ps1
```

It enables the APIs, creates a Firestore database if there is none, creates a service account with only
`Vertex AI User` and `Cloud Datastore User`, and deploys. No keys are stored anywhere: Cloud Run uses the
service account. Cost guards for a public demo link: 5-minute sessions, at most 2 instances.
Also set a budget alert: Billing → Budgets & alerts → create budget for the project.

If the project already has a Firestore database in *Datastore mode*, use a new Firestore-native database
or keep `STORE=local` for the demo.

## Connect a real EHS system

Set `EHS=servicenow` with `SN_INSTANCE`, `SN_USER`, `SN_PASSWORD` (a free ServiceNow developer instance
works). Confirmed permit requests and *approved* near-miss reports are then created as records through the
Table API. SAP EHS (S/4HANA Incident Management) is the next adapter: one new class in `app/ehs.py`.

## Demo video

`demo/` records the demo video automatically: Playwright drives the real app, worker lines go into a
virtual microphone, and every Gemini reply is live. See `demo/README.md`.

## Tests

```powershell
pip install pytest
python -m pytest -q
```

The tests cover sign-in and roles (wrong PIN, forged token, worker cannot approve), the rules in code (unknown asset, missing standby, no SOP, confirm in the same turn is
refused, gas limits) and a full WebSocket session against a fake Gemini Live session.
