"""Drive the real app with Playwright and record screen + sound, for the demo video.

  python demo/record.py --show                                  (app running locally on :8080)
  python demo/record.py --url https://...run.app --show

Start the local app from a clean state first (delete data/runtime.json), so IDs start at PR-1001 / NM-0231.
Needs demo/out/audio from demo/voice.py. Writes demo/out/video/screen.mp4, demo/out/live.wav
(the worker lines and Gemini's live spoken replies, exactly as played) and demo/out/timeline.json.

How it works: the page gets a virtual microphone. Holding the talk button plays a worker clip into it,
so the app streams it to Gemini Live like a real mic. Every sound the page plays (the worker clip and
Gemini's reply) is captured with its timestamp. Nothing Gemini says is scripted.
"""
import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from script import CAPTION, NAR_KEYS, WORKER_KEYS  # noqa: E402

OUT = Path(os.environ.get("DEMO_OUT", HERE / "out"))
load_dotenv(HERE.parent / ".env")
SN_QUERY = ("short_descriptionLIKEPermit request^ORshort_descriptionLIKENear miss"
            "^short_descriptionNOT LIKEconnection test^ORDERBYDESCsys_created_on")
W, H, SCALE = 1280, 720, 2
MIX_RATE = 48000
TURN_TIMEOUT = float(os.environ.get("DEMO_TURN_TIMEOUT", "60"))
START_TIMEOUT = float(os.environ.get("DEMO_START_TIMEOUT", "25"))
QUIET_MS = 2500   # no new Gemini audio for this long, after its final 'turn done', means the reply is over

HOOKS = r"""
(() => {
  // --- virtual microphone: the app's getUserMedia gets a stream we can play clips into ---
  let micCtx = null, micDest = null;
  const mic = () => { if (!micCtx) { micCtx = new AudioContext({sampleRate: 48000}); micDest = micCtx.createMediaStreamDestination(); } };
  navigator.mediaDevices.getUserMedia = async () => { mic(); await micCtx.resume(); return micDest.stream; };
  window.__demoSpeak = async (b64) => {
    mic(); await micCtx.resume();
    const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
    const buf = await micCtx.decodeAudioData(bytes.buffer);
    const s = micCtx.createBufferSource(); s.buffer = buf; s.__kind = 'worker'; s.connect(micDest); s.start();
    return buf.duration;
  };
  // --- capture every sound the page plays, with its start time ---
  const rec = []; window.__demoRec = rec;
  const ev = window.__demoEv = {turns: 0, drafts: 0, actions: [], ready: 0, sources: [], lastAgentAt: 0, lastTurnAt: 0,
                               toolsOpen: 0, lastToolAt: 0};
  const start0 = AudioBufferSourceNode.prototype.start, stop0 = AudioBufferSourceNode.prototype.stop;
  AudioBufferSourceNode.prototype.start = function (when, ...rest) {
    const ctx = this.context, w = when || 0;
    const e = {t: performance.now() + Math.max(0, w - ctx.currentTime) * 1000, rate: this.buffer.sampleRate,
               data: this.buffer.getChannelData(0).slice(), kind: this.__kind || 'agent', stopAt: null};
    rec.push(e); this.__e = e;
    if (e.kind === 'agent') ev.lastAgentAt = performance.now();
    return start0.call(this, when, ...rest);
  };
  AudioBufferSourceNode.prototype.stop = function (...a) {
    if (this.__e && this.__e.stopAt === null) this.__e.stopAt = performance.now();
    return stop0.apply(this, a);
  };
  window.__demoAgentChunks = () => rec.filter(e => e.kind === 'agent').length;
  window.__demoPlayingUntil = () => rec.filter(e => e.kind === 'agent').reduce((m, e) => {
    const end = e.stopAt !== null ? Math.min(e.stopAt, e.t + e.data.length / e.rate * 1000) : e.t + e.data.length / e.rate * 1000;
    return Math.max(m, end); }, 0);
  window.__demoDump = () => rec.splice(0).map(e => {
    let n = e.data.length;
    if (e.stopAt !== null) n = Math.max(0, Math.min(n, Math.floor((e.stopAt - e.t) / 1000 * e.rate)));
    const i16 = new Int16Array(n);
    for (let k = 0; k < n; k++) i16[k] = Math.max(-1, Math.min(1, e.data[k])) * 32767;
    const u8 = new Uint8Array(i16.buffer); let s = '';
    for (let k = 0; k < u8.length; k += 0x8000) s += String.fromCharCode.apply(null, u8.subarray(k, k + 0x8000));
    return {t: e.t, rate: e.rate, kind: e.kind, b64: btoa(s)};
  });
  // --- watch the app's events: turns, drafts, actions ---
  const WS = window.WebSocket;
  window.WebSocket = function (...a) {
    const ws = new WS(...a);
    ws.addEventListener('message', m => {
      if (typeof m.data !== 'string') return;
      const e = JSON.parse(m.data);
      if (e.type === 'turn_done') { ev.turns++; ev.lastTurnAt = performance.now(); }
      if (e.type === 'draft') ev.drafts++;
      if (e.type === 'tool_start') ev.toolsOpen += e.names.length;
      if (e.type === 'tool') { ev.toolsOpen = Math.max(0, ev.toolsOpen - 1); ev.lastToolAt = performance.now(); }
      if (e.type === 'ready') ev.ready++;
      if (e.type === 'action') ev.actions.push(e.kind + ':' + e.status);
      if (e.type === 'sources') ev.sources.push(...e.ids.map(i => i.id));
    });
    return ws;
  };
  window.WebSocket.prototype = WS.prototype;
  Object.assign(window.WebSocket, {CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3});
})();
"""

OVERLAY = r"""
window.__ov = (() => {
  const css = `
    #demo-cap{position:fixed;left:50%;bottom:132px;transform:translateX(-50%);max-width:1060px;z-index:99999;
      background:rgba(10,16,30,.88);color:#fff;font:600 19px/1.4 system-ui,sans-serif;padding:10px 20px;
      border-radius:10px;text-align:center;box-shadow:0 6px 24px rgba(0,0,0,.25);transition:opacity .3s}
    #demo-cap.worker{background:rgba(120,70,0,.92)}
    #demo-badge{position:fixed;top:64px;right:16px;z-index:99999;background:#fff;color:#101a2e;border-radius:99px;
      font:600 12px system-ui,sans-serif;padding:5px 12px;box-shadow:0 2px 10px rgba(0,0,0,.25)}
    #demo-card{position:fixed;inset:0;z-index:100000;background:#101a2e;color:#fff;display:flex;flex-direction:column;
      align-items:center;justify-content:center;text-align:center;font-family:system-ui,sans-serif;padding:40px}
    #demo-card h1{font-size:54px;margin:0 0 14px;letter-spacing:-1px}
    #demo-card p{font-size:21px;color:#b9c4d6;margin:6px 0;max-width:960px}
    #demo-card .tag{margin-top:26px;font-size:15px;color:#f0b429;font-weight:600}
    .demo-ring{outline:3px solid #f0b429 !important;outline-offset:4px;border-radius:8px}`;
  const el = (id) => {
    let e = document.getElementById(id);
    if (!e) {
      if (!document.getElementById('demo-css')) { const s = document.createElement('style'); s.id = 'demo-css'; s.textContent = css; document.head.appendChild(s); }
      e = document.createElement('div'); e.id = id; document.body.appendChild(e);
    }
    return e;
  };
  return {
    caption(t, worker) { const e = el('demo-cap'); e.textContent = t; e.className = worker ? 'worker' : ''; e.style.opacity = t ? 1 : 0; },
    badge(t) { el('demo-badge').textContent = t; },
    card(title, lines, tag) { const e = el('demo-card');
      e.innerHTML = `<h1>${title}</h1>${lines.map(l => `<p>${l}</p>`).join('')}<div class="tag">${tag || ''}</div>`; e.style.display = 'flex'; },
    uncard() { const e = document.getElementById('demo-card'); if (e) e.style.display = 'none'; },
    ring(sel, ms) { const e = document.querySelector(sel); if (!e) return; e.classList.add('demo-ring'); setTimeout(() => e.classList.remove('demo-ring'), ms || 2600); },
  };
})();
"""

BADGE = "Live Gemini replies · worker voices synthesised for this demo · sample data"


class Screencast:
    """Chrome's rendered frames (JPEG) with timestamps, via the DevTools protocol (2x pixel density)."""

    def __init__(self, ctx, page, folder):
        self.folder = folder
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        self.frames = []
        self.cdp = ctx.new_cdp_session(page)
        self.cdp.on("Page.screencastFrame", self._on_frame)

    def _on_frame(self, p):
        name = f"{len(self.frames):06d}.jpg"
        (self.folder / name).write_bytes(base64.b64decode(p["data"]))
        self.frames.append((p["metadata"]["timestamp"], name))
        try:
            self.cdp.send("Page.screencastFrameAck", {"sessionId": p["sessionId"]})
        except Exception:
            pass

    def start(self):
        self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 92, "everyNthFrame": 1,
                                               "maxWidth": W * SCALE, "maxHeight": H * SCALE})

    def stop(self):
        self.cdp.send("Page.stopScreencast")

    def to_video(self, t0_wall, end, out_path):
        import imageio_ffmpeg
        frames = sorted((ts - t0_wall, name) for ts, name in self.frames)
        if not frames:
            sys.exit("No screencast frames were captured")
        before = [f for f in frames if f[0] <= 0]
        frames = ([(0.0, before[-1][1])] if before else []) + [f for f in frames if f[0] > 0]
        frames[0] = (0.0, frames[0][1])
        lines = []
        for i, (t, name) in enumerate(frames):
            nxt = frames[i + 1][0] if i + 1 < len(frames) else max(end, t + 0.04)
            lines += [f"file '{name}'", f"duration {max(nxt - t, 0.001):.4f}"]
        lines.append(f"file '{frames[-1][1]}'")
        (self.folder / "frames.txt").write_text("\n".join(lines))
        w, h = W * SCALE, H * SCALE
        cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
               "-i", str(self.folder / "frames.txt"),
               "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease:in_range=pc:out_range=tv,"
                      f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,fps=30,format=yuv420p",
               "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", str(out_path)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            sys.exit(r.stderr)
        print(f"  stitched {len(frames)} frames at {w}x{h}")


class Director:
    def __init__(self, page, durations):
        self.page, self.dur = page, durations
        self.t0 = time.monotonic()
        self.t0_wall = time.time()
        self.events, self.busy_until, self.audio = [], 0.0, []

    def now(self):
        return time.monotonic() - self.t0

    def pause(self, s):
        self.page.wait_for_timeout(s * 1000)

    def finish(self):
        left = self.busy_until - self.now()
        if left > 0:
            self.pause(left)

    def say(self, key, wait=False):
        """Narration line: subtitle now, voice placed here by assemble.py."""
        self.finish()
        self.page.evaluate("t => __ov.caption(t)", CAPTION[key])
        self.events.append({"key": key, "start": round(self.now(), 2)})
        self.busy_until = self.now() + self.dur[key] + 0.35
        if wait:
            self.finish()

    def ring(self, sel, ms=2600):
        self.page.evaluate("([s, m]) => __ov.ring(s, m)", [sel, ms])

    def ev(self):
        return self.page.evaluate("() => ({...__demoEv, chunks: __demoAgentChunks()})")

    # --- talking to the app ---
    def press(self):
        box = self.page.locator("#talk").bounding_box()
        self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        self.page.mouse.down()

    def speak(self, key, finish_first=True):
        """Hold the button, play the worker's line into the virtual mic, release."""
        if finish_first:
            self.finish()
        self.page.evaluate("([t, w]) => __ov.caption(t, w)", [CAPTION[key], True])
        self.press()
        self.pause(0.25)
        b64 = base64.b64encode((OUT / "audio" / f"{key}.wav").read_bytes()).decode()
        dur = self.page.evaluate("b => __demoSpeak(b)", b64)
        self.pause(dur + 0.35)
        self.page.mouse.up()
        snap = self.ev()
        print(f"  said {key} ({dur:.1f}s)")
        return snap

    def wait_reply(self, snap, what):
        """Wait until Gemini has started speaking, has finished its turn, and its audio has finished playing.

        Gemini can send 'turn done' before its audio (around tool calls) and can pause mid-answer, so
        we need all of: new audio arrived, a 'turn done' AFTER the last audio, a quiet spell, playback over.
        """
        t = time.monotonic()
        try:
            self.page.wait_for_function("n => __demoAgentChunks() > n", arg=snap["chunks"],
                                        timeout=START_TIMEOUT * 1000, polling=100)
        except Exception:
            print(f"  ! Gemini did not start speaking for {what} within {START_TIMEOUT:.0f}s, continuing")
            self.page.evaluate("() => __ov.caption('')")
            return
        try:
            self.page.wait_for_function(
                """([n, q, tool0]) => { const e = __demoEv, now = performance.now();
                     const played = __demoPlayingUntil() < now - 250, quiet = now - e.lastAgentAt;
                     if (e.toolsOpen > 0 || !played) return false;            // a tool (e.g. ServiceNow) is running
                     const toolNow = e.lastToolAt > tool0;                    // a tool ran in this reply...
                     const spokeAfterTool = !toolNow || e.lastAgentAt > e.lastToolAt;   // ...so wait for speech after it
                     // normal end: speech after any tool, a 'turn done' after the last audio, a quiet spell;
                     // safety net: 8 s of silence with nothing running
                     return (spokeAfterTool && e.turns > n && e.lastTurnAt > e.lastAgentAt && quiet > q)
                            || (quiet > 8000 && now - e.lastToolAt > 8000); }""",
                arg=[snap["turns"], QUIET_MS, snap["lastToolAt"]], timeout=TURN_TIMEOUT * 1000, polling=200)
        except Exception:
            print(f"  ! reply for {what} still going after {TURN_TIMEOUT:.0f}s, continuing")
            print("    debug:", self.page.evaluate("() => ({t: __demoEv.turns, lt: __demoEv.lastTurnAt, la: __demoEv.lastAgentAt, pu: __demoPlayingUntil(), now: performance.now()})"), snap)
        print(f"    reply to {what} finished after {time.monotonic() - t:.1f}s")
        self.page.evaluate("() => __ov.caption('')")

    def wait_speaking(self, chunks_before, timeout_s=15):
        try:
            self.page.wait_for_function("n => __demoAgentChunks() > n", arg=chunks_before,
                                        timeout=timeout_s * 1000, polling=100)
            return True
        except Exception:
            return False

    def turn(self, key, what=None):
        snap = self.speak(key)
        self.wait_reply(snap, what or key)

    def sign_in(self, user_id, pin):
        p = self.page
        if p.locator("#signin").is_hidden():
            p.locator("#who button").click()
            self.pause(0.4)
        p.select_option("#siuser", user_id)
        self.pause(0.5)
        p.locator("#sipin").press_sequentially(pin, delay=120)
        self.pause(0.3)
        p.locator(".si button").click()
        p.wait_for_selector("#signin", state="hidden")

    def start_session(self):
        n = self.ev()["ready"]
        self.page.locator("#talk").click()
        self.page.wait_for_function("n => __demoEv.ready > n", arg=n, timeout=30000)
        self.pause(0.6)

    def page_clock(self):
        """Wall-clock time of the page's performance.now() == 0, measured (not trusted from timeOrigin)."""
        best = None
        for _ in range(5):
            a = time.time()
            perf = self.page.evaluate("() => performance.now()")
            b = time.time()
            if best is None or b - a < best[0]:
                best = (b - a, (a + b) / 2 - perf / 1000)
        return best[1]

    def collect_audio(self):
        """Take what the page played so far, with wall-clock times. Call before leaving a page."""
        zero = self.page_clock()
        for e in self.page.evaluate("() => __demoDump()"):
            e["w"] = (zero + e.pop("t") / 1000) * 1000
            self.audio.append(e)


def servicenow_scene(page, d):
    """Open the ServiceNow instance and show the incidents our app created. Skipped if ServiceNow is slow."""
    base = f"https://{os.environ['SN_INSTANCE']}.service-now.com"
    worker_url = page.url
    try:
        page.goto(base + "/login.do", wait_until="domcontentloaded", timeout=30000)
        if page.locator("#user_name").count():
            page.fill("#user_name", os.environ["SN_USER"])
            page.fill("#user_password", os.environ["SN_PASSWORD"])
            page.locator("#sysverb_login").click()
            page.wait_for_load_state("domcontentloaded", timeout=30000)
        page.goto(f"{base}/incident_list.do?sysparm_query={SN_QUERY}", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector("table.list2_body, table.data_list_table", timeout=20000)
        page.evaluate("t => __ov.badge(t)", "ServiceNow developer instance · records created by Policy Vault Voice")
        d.say("servicenow")
        d.pause(1.0)
        page.evaluate("""() => { const r = document.querySelectorAll('table.list2_body tr.list_row, table.data_list_table tbody tr');
            for (const x of Array.from(r).slice(0, 2)) x.classList.add('demo-ring'); }""")
        d.finish()
        d.pause(1.5)
        print("  ServiceNow scene recorded")
    except Exception as ex:
        print(f"  ! ServiceNow scene skipped: {type(ex).__name__}: {str(ex)[:120]}")
        try:
            page.goto(worker_url, wait_until="networkidle")
        except Exception:
            pass


def mix_live(entries, t0_wall, end, path):
    track = np.zeros(int((end + 2) * MIX_RATE), np.float32)
    for e in entries:
        pcm = np.frombuffer(base64.b64decode(e["b64"]), np.int16).astype(np.float32)
        if not len(pcm):
            continue
        if e["rate"] != MIX_RATE:
            x = np.arange(int(len(pcm) * MIX_RATE / e["rate"])) * e["rate"] / MIX_RATE
            pcm = np.interp(x, np.arange(len(pcm)), pcm).astype(np.float32)
        at = int((e["w"] / 1000 - t0_wall) * MIX_RATE)
        if at < 0:
            pcm, at = pcm[-at:], 0
        seg = track[at:at + len(pcm)]
        seg += pcm[:len(seg)]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(MIX_RATE)
        w.writeframes(np.clip(track, -32768, 32767).astype(np.int16).tobytes())


def run(url, show, scenes):
    durations = json.loads((OUT / "audio" / "durations.json").read_text())
    missing = [k for k in NAR_KEYS + WORKER_KEYS if k not in durations]
    if missing:
        sys.exit(f"Missing clips {missing}: run python demo/voice.py first")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not show, args=["--autoplay-policy=no-user-gesture-required"])
        ctx = browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=SCALE)
        ctx.add_init_script(HOOKS)
        ctx.add_init_script(OVERLAY)
        page = ctx.new_page()
        page.on("console", lambda m: m.type == "error" and print("  console:", m.text))
        cast = Screencast(ctx, page, OUT / "frames")
        d = Director(page, durations)
        cast.start()
        page.goto(url + "/", wait_until="networkidle")
        page.evaluate("""() => __ov.card('Policy Vault Voice',
            ['The why behind every safety rule, by voice, in the worker\\'s language.',
             'Hindi · Tamil · English · on the Gemini Live API'],
            'Gemini Live · Vertex AI · Cloud Run · Firestore')""")
        d.pause(0.6)
        lead_in = d.now()
        d.say("intro", wait=True)
        page.evaluate("() => __ov.uncard()")
        page.evaluate("t => __ov.badge(t)", BADGE)

        if "tank" in scenes or "permit" in scenes:
            d.say("ravi")
            d.sign_in("W-101", "1111")
            d.start_session()
        if "tank" in scenes:
            d.turn("w_tank")
            d.ring("#chat .msg.agent:last-of-type .chips", 3500)
            d.say("why", wait=True)
        if "permit" in scenes:
            d.say("permit", wait=True)
            snap = d.speak("w_permit")
            if d.wait_speaking(snap["chunks"]):          # Gemini starts the read-back...
                d.pause(2.2)
                snap = d.speak("w_fix", finish_first=False)   # ...and Ravi cuts in to change the time
            d.wait_reply(snap, "read-back after the correction")
            if d.ev()["drafts"] == 0:
                print("  ! no draft yet: repeating the permit request")
                d.turn("w_permit")
            d.ring("#drafts .draft:first-child", 3000)
            d.turn("w_yes")
            d.ring("#drafts .draft:first-child", 3000)
            d.ring("#log", 3000)
            d.pause(0.8)
            d.say("permit_done", wait=True)
        if "nearmiss" in scenes:
            d.say("murugan")
            d.sign_in("W-102", "2222")
            d.start_session()
            drafts = d.ev()["drafts"]
            d.turn("w_nm")
            if d.ev()["drafts"] == drafts:
                d.turn("w_nm_more")                       # answer its follow-up question
            if d.ev()["drafts"] == drafts:
                d.turn("w_nm_more")
            d.ring("#drafts .draft:first-child", 3000)
            d.turn("w_aamaa")
            d.ring("#drafts .draft:first-child", 3000)
            d.pause(0.8)
            d.say("nm_done", wait=True)
        if "officer" in scenes:
            d.collect_audio()                             # leaving the page: keep what it played
            page.goto(url + "/officer", wait_until="networkidle")
            page.evaluate("t => __ov.badge(t)", BADGE)
            d.say("officer")
            page.locator("#pin").press_sequentially("9999", delay=120)
            page.locator("#login button").click()
            page.wait_for_selector("#main:not([hidden])")
            d.pause(1.0)
            approve = page.locator("#pending .approve").first
            if approve.count():
                approve.evaluate("e => e.closest('.card').classList.add('demo-ring')")
                d.pause(1.5)
                approve.click()
                d.pause(1.5)
                page.evaluate("() => document.querySelector('#reviewed .card')?.classList.add('demo-ring')")
            d.finish()
            d.pause(1.0)
            page.goto(url + "/", wait_until="networkidle")
            page.evaluate("t => __ov.badge(t)", BADGE)
        if "servicenow" in scenes and os.getenv("EHS") == "servicenow" and os.getenv("SN_INSTANCE"):
            servicenow_scene(page, d)
        if "recall" in scenes:
            d.say("priya")
            d.sign_in("W-103", "3333")
            d.start_session()
            d.turn("w_recent")
            d.ring("#chat .msg.agent:last-of-type .chips", 3500)
            d.pause(1.0)

        d.collect_audio()
        page.evaluate("""() => __ov.card('Policy Vault Voice',
            ['0 wrong safety answers in 18 test runs, quiet and with factory noise',
             '~1.1 s from button release to first word, measured',
             'Read-back before every write · gas limits in code · officer approval gate'],
            'Team Human in the loop · Gemini Live API on Vertex AI')""")
        page.evaluate("() => __ov.caption('')")
        d.say("close", wait=True)
        d.pause(1.2)
        end = d.now()
        cast.stop()
        page.wait_for_timeout(300)
        ctx.close()
        browser.close()

    (OUT / "video").mkdir(parents=True, exist_ok=True)
    cast.to_video(d.t0_wall, end, OUT / "video" / "screen.mp4")
    mix_live(d.audio, d.t0_wall, end, OUT / "live.wav")
    (OUT / "timeline.json").write_text(json.dumps({"events": d.events, "lead_in": round(lead_in, 2),
                                                   "end": round(end, 2)}, indent=1))
    print(f"Recorded {end - lead_in:.0f}s of video, {len(d.audio)} live audio pieces -> {OUT}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--show", action="store_true", help="show the browser while recording")
    ap.add_argument("--scenes", default="tank,permit,nearmiss,officer,servicenow",
                    help="comma list: tank,permit,nearmiss,officer,recall")
    a = ap.parse_args()
    run(a.url.rstrip("/"), a.show, set(a.scenes.split(",")))
