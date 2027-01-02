"""Capture the 1280×800 README screenshots with headless Chrome and verify the layout.

Runs the real backend (serving web/dist) with a throwaway SQLite DB and drives Chrome over the DevTools
protocol:

    docs/screenshot-idle.png     idle console (Watch Live Calls, labelled demo ER directory)
    docs/screenshot-handoff.png  ?demo=1 while the vet is ringing: "Bridging (Whispering Rev 2 to Vet)", unchecked
    docs/screenshot-console.png  ?demo=1 end state (Biscuit · dog · chocolate): vet pressed 1, Care & ER Map tab
    docs/screenshot-sbar.png     ?demo=2 end state (Mochi · cat · Easter lily), 1-page ER intake sheet preview
    docs/screenshot-toxin-guide.png  Toxin Guide over Biscuit's case, showing the same 86.7 mg/kg
    docs/screenshot-live.png     Watch Live Calls: a Twilio-protocol phone call after the vet accepted

It also opens every tab and both intake sheets, prints each sheet to PDF to prove it is one page, runs live checks in
the Toxin Guide, downloads the SBAR Markdown and the audit JSON through the real buttons and reads both files back.
It drives a phone call over `/ws/relay` with Twilio's webhooks while the console watches, and a red-flag simulator call
whose vet transfer is accepted with the on-screen button. It fails on clipping, overlap, overflow, a wrong figure, a
handoff checked off before the vet accepts, a demo clinic told to a phone caller, a secret or owner name in a download,
any console error or exception, and any HTTP 4xx/5xx.

    .venv/bin/python scripts/capture_screenshots.py

Environment (all optional): CAPTURE_PORT (server port), CHROME_PROFILE_DIR (Chrome --user-data-dir, deleted
afterwards), CAPTURE_TMP_DIR (scratch space), TAB_SHOTS_DIR (keep the extra screenshots and PDFs), CHROME_BIN,
DEMO_LIMIT_S.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import websockets

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
TMP = Path(os.environ.get("CAPTURE_TMP_DIR") or ROOT) / ".tmp-capture"
PROFILE = Path(os.environ.get("CHROME_PROFILE_DIR") or TMP / "chrome")
CHROME = os.environ.get("CHROME_BIN", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
DEMO_LIMIT_S = float(os.environ.get("DEMO_LIMIT_S", "60"))
TAB_SHOTS_DIR = os.environ.get("TAB_SHOTS_DIR")
TAB_IDS = ("transcript", "handoff", "audit")
CASES = {"biscuit": "1", "mochi": "2"}
DOWNLOADS = TMP / "downloads"
# What each replay must end on, and what must never appear in a downloaded file.
EXPECTED = {
    "biscuit": {"dose": "86.7", "verdict": "RED", "guide": "86.7 mg/kg", "sbar": "= 86.7 mg/kg theobromine",
                "pin": "2409", "owner": ("Maya", "Chen")},
    "mochi": {"dose": None, "verdict": "RED", "guide": "Any exposure", "sbar": "no safe dose of any true lily",
              "pin": "6280", "owner": ("Carlos", "Mendez")},
}
# Live what-if checks in the Toxin Guide: (field values to set, verdict, headline figure).
WHAT_IF = {
    "biscuit": [
        ({"toxin": "xylitol", "weight": "10", "unit": "g", "amount": "0.999"}, "AMBER", "99.9 mg/kg"),
        ({"amount": "1"}, "RED", "100.0 mg/kg"),
        ({"amount": "5"}, "RED", "500.0 mg/kg"),
    ],
    "mochi": [
        ({"toxin": "peruvian_lily"}, "GREEN", "Any exposure"),
        ({"toxin": "peace_lily"}, "AMBER", "Any exposure"),
        ({"toxin": "lilies"}, "RED", "Any exposure"),
    ],
}
# Synthetic, built at run time: a CallSid for the phone leg and a 555 vet line that is never dialed (TwiML only).
PHONE_SID = "CA" + "0123456789abcdef" * 2
VET_LINE = "+12065550111"
CALLER = "+12065550100"
DEMO_CLINIC_TEXT = ("Lake Union 24/7", "Harborview", "Metro Veterinary", "Fairview", "Pier Street", "Meridian Ave", "LKU-", "MVS-")
PHONE_OR_TOKEN = re.compile(r"\+\d{8,15}|\b\d{3}[-. ]\d{3}[-. ]\d{4}\b|\b(?:AC|SK|CA)[0-9a-f]{32}\b|\bsk-[\w-]{16,}|AIza[\w-]{35,}")
# Screenshots must never reach a real provider, whatever the shell exports.
PRIVATE_ENV = ("TWILIO_", "GEMINI_", "ANTHROPIC_", "OPENAI_", "CONSOLE_API_KEY", "PUBLIC_BASE_URL", "ER_VET_NUMBER", "PAWLINE_CLINIC")

LAYOUT_PROBE = r"""
(() => {
  const vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
  const out = { scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight, vw, vh,
                offscreen: [], clipped: [], overflowing: [], overlapping: [] };
  const sheet = document.querySelector('.sheet-overlay');
  for (const el of document.querySelectorAll(sheet ? '.sheet-overlay *' : '.app *')) {
    if (el.closest('.drawer') || el.classList.contains('sr-only')) continue;
    const r = el.getBoundingClientRect();
    const scrolled = el.closest('.t-list, .phone-thread, .whisper-body, .audit-card');
    if (r.width && (r.right > vw + 0.5 || r.left < -0.5 || (!scrolled && (r.bottom > vh + 0.5 || r.top < -0.5))))
      out.offscreen.push(String(el.className || el.tagName));
  }
  const clipSel = '.clinic-name, .section-head h2, .btn, .status-pill, .soft-pill, .tab, .map-pin, .disclaimer, .hero-title, '
    + '.capsule-text, .pin-status, .toggle, .crumbs, .case-title, .delta, .band-label, .clinic-wait, .tag, '
    + '.sbar-case, .sbar-row dd p, .sbar-row dt, .sbar-flags li, .section-sub, .case-opt, .case-switch, .step-body, '
    + '.journey ol, .hero-head, .meta-pill, .ip-page p, .ip-page li, .ip-page dd, .ip-page h1, .ip-page h2, '
    + '.tabs-row, .transfer-bar, .transfer-label, .transfer-state-label, .watch-note, .er-honest p, .er-honest li, '
    + '.ip-trail td, .ip-acuity, .ip-patient, .sheet-side, .voice-telemetry, .voice-telemetry-metric, .ip-voice-latency';
  for (const el of document.querySelectorAll(clipSel)) {
    if (el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).display !== 'inline')
      out.clipped.push(String(el.className || el.tagName) + ': ' + el.textContent.slice(0, 80));
  }
  // Fixed-height planes must fit without hidden scrolling at 1280x800, and the sheet must fit its paper.
  for (const el of document.querySelectorAll('.rail, .tab-panel, .ip-page')) {
    if (el.scrollHeight > el.clientHeight + 1) out.overflowing.push(`${el.className} ${el.scrollHeight}>${el.clientHeight}`);
  }
  const paper = sheet?.querySelector('.ip-paper')?.getBoundingClientRect();
  if (paper) {
    out.paper = { width: Math.round(paper.width), height: Math.round(paper.height) };
    if (Math.abs(paper.height - paper.width * 11 / 8.5) > 2) out.overflowing.push('paper grew past 8.5×11');
  }
  // Neighbours that must never collide.
  const groups = ['.topnav > *', '.crumbs > *', '.journey .step-body', '.hero-head > *', '.sheet-stage > *', '.tabs-row > *',
                  '.ip-page > *', '.care-side > *', '.ip-acuity > *', '.voice-telemetry > *'];
  for (const sel of groups) {
    const rects = [...document.querySelectorAll(sel)].map((e) => [e, e.getBoundingClientRect()]).filter(([, r]) => r.width && r.height);
    for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) {
      const [a, p] = rects[i], [b, q] = rects[j];
      if (a.parentElement === b.parentElement || sel.includes('step-body'))
        if (Math.min(p.right, q.right) - Math.max(p.left, q.left) > 1 && Math.min(p.bottom, q.bottom) - Math.max(p.top, q.top) > 1)
          out.overlapping.push(`${sel}: ${a.className || a.tagName} × ${b.className || b.tagName}`);
    }
  }
  out.tab = document.querySelector('.tab-on')?.textContent;
  out.dose = document.querySelector('[data-testid="dose"]')?.textContent;
  out.title = document.querySelector('.hero-title')?.textContent;
  out.status = document.querySelector('.status-pill')?.textContent;
  out.journey = [...document.querySelectorAll('.journey .step')].map((s) =>
    `${s.dataset.step}:${s.className.replace('step step-', '')}:${s.querySelector('.step-detail')?.textContent ?? ''}`);
  out.case = document.querySelector('.case-on')?.textContent;
  out.rolled = document.querySelectorAll('del.rolled').length;
  out.latency = Object.fromEntries([...document.querySelectorAll('.voice-telemetry-metric')].map((el) =>
    [el.dataset.metric, el.querySelector('dd').textContent.trim()]));
  out.heardRollbacks = Number(document.querySelector('.voice-telemetry-rollback strong')?.textContent);
  out.printLatency = sheet?.querySelector('.ip-voice-latency')?.textContent ?? null;
  out.osVoice = document.querySelector('.toggle')?.textContent;
  out.transfer = document.querySelector('.transfer-bar .transfer-label')?.textContent ?? null;
  out.vetButton = document.querySelector('.transfer-bar button')?.textContent ?? null;
  out.directory = document.querySelector('.er')?.dataset.directory ?? null;
  out.erText = document.querySelector('.er')?.textContent ?? null;
  out.buttons = [...document.querySelectorAll('.voice button')].map((b) => b.textContent.trim()).filter((t) => t.length > 3);
  out.watchNote = document.querySelector('.watch-note')?.textContent ?? null;
  out.lineText = document.querySelector('.line-text')?.textContent ?? null;
  out.acuity = sheet?.querySelector('.ip-code')?.textContent;
  out.eta = sheet?.querySelector('.ip-eta strong')?.textContent;
  return out;
})()
"""

GUIDE_PROBE = r"""
(() => {
  const g = document.querySelector('.guide');
  if (!g) return null;
  const box = g.getBoundingClientRect();
  const clipped = [], outside = [];
  for (const el of g.querySelectorAll('*')) {
    if (el.classList.contains('sr-only')) continue;
    const r = el.getBoundingClientRect();
    if (r.width && (r.right > box.right + 0.5 || r.left < box.left - 0.5)) outside.push(String(el.className || el.tagName));
  }
  for (const el of g.querySelectorAll('.btn, .tg-verdict, .tg-formula, .tg-table td, .tg-table th, .tg-seg button, .tg-field')) {
    if (el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).display !== 'inline')
      clipped.push(String(el.className || el.tagName) + ': ' + el.textContent.slice(0, 80));
  }
  if (g.scrollWidth > g.clientWidth + 1) outside.push('drawer scrolls sideways');
  const verdict = g.querySelector('.tg-verdict');
  if (verdict && g.scrollTop === 0 && verdict.getBoundingClientRect().bottom > innerHeight) outside.push('verdict below fold');
  return { verdict: verdict?.querySelector('strong')?.textContent, figure: g.querySelector('.tg-dose')?.textContent,
           rows: g.querySelectorAll('.tg-table tbody tr').length, clipped, outside };
})()
"""

PROBLEMS = ("offscreen", "clipped", "overflowing", "overlapping")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ensure_free(port: int) -> None:
    """Refuse to start if someone else is already listening: we would end up testing their server."""
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))


def wait_http(url: str, timeout: float = 20) -> None:
    end = time.time() + timeout
    while time.time() < end:
        try:
            if httpx.get(url, timeout=1).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"timed out waiting for {url}")


class CDP:
    """Just enough DevTools protocol: calls, plus a log of every console error and HTTP failure."""

    def __init__(self, ws):
        self.ws = ws
        self.n = 0
        self.errors: list[str] = []
        self.responses = 0

    def _event(self, msg: dict) -> None:
        method, p = msg.get("method"), msg.get("params", {})
        if method == "Runtime.exceptionThrown":
            self.errors.append("exception: " + str(p["exceptionDetails"].get("text")))
        elif method == "Runtime.consoleAPICalled" and p.get("type") in {"error", "warning", "assert"}:
            self.errors.append(f"console.{p['type']}: " + " ".join(str(a.get("value", a.get("description"))) for a in p["args"]))
        elif method == "Log.entryAdded" and p["entry"].get("level") in {"error", "warning"}:
            self.errors.append(f"log.{p['entry']['level']}: {p['entry'].get('text')} {p['entry'].get('url', '')}")
        elif method == "Network.responseReceived":
            self.responses += 1
            if p["response"]["status"] >= 400:
                self.errors.append(f"HTTP {p['response']['status']}: {p['response']['url']}")
        elif method == "Network.loadingFailed" and not p.get("canceled"):
            self.errors.append("network: " + str(p.get("errorText")))
        elif method == "Network.webSocketFrameError":
            self.errors.append("websocket: " + str(p.get("errorMessage")))

    async def call(self, method: str, **params):
        self.n += 1
        my = self.n
        await self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})
            self._event(msg)

    async def pump(self, seconds: float) -> None:
        """Wait while still collecting events."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            try:
                self._event(json.loads(await asyncio.wait_for(self.ws.recv(), left)))
            except TimeoutError:
                return

    async def js(self, expression: str):
        r = await self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        return r["result"].get("value")

    async def until(self, expression: str, limit_s: float) -> None:
        end = time.monotonic() + limit_s
        while not await self.js(expression):
            if time.monotonic() > end:
                raise RuntimeError(f"timed out: {expression}")
            await self.pump(0.25)


async def capture(cdp: CDP, path: Path) -> dict:
    report = await cdp.js(LAYOUT_PROBE)
    shot = await cdp.call("Page.captureScreenshot", format="png", captureBeyondViewport=False)
    path.write_bytes(base64.b64decode(shot["data"]))
    return report


async def click(cdp: CDP, selector: str, settle: float = 0.8) -> None:
    if not await cdp.js(f"!!document.querySelector('{selector}')"):
        raise RuntimeError(f"nothing to click: {selector}")
    await cdp.js(f"document.querySelector('{selector}').click()")
    await cdp.pump(settle)


async def press_escape(cdp: CDP) -> None:
    for kind in ("keyDown", "keyUp"):
        await cdp.call("Input.dispatchKeyEvent", type=kind, key="Escape", code="Escape", windowsVirtualKeyCode=27)
    await cdp.pump(0.3)


async def pdf_pages(cdp: CDP, path: Path) -> int:
    pdf = base64.b64decode((await cdp.call("Page.printToPDF", printBackground=True, preferCSSPageSize=True))["data"])
    path.write_bytes(pdf)
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", pdf))


async def click_text(cdp: CDP, scope: str, label: str, settle: float = 0.8) -> None:
    """Click the button with this label, as the user would find it."""
    found = f"[...document.querySelectorAll('{scope} button')].find((b) => b.textContent.trim() === {json.dumps(label)})"
    if not await cdp.js(f"!!{found}"):
        raise RuntimeError(f"no button '{label}' in {scope}")
    await cdp.js(f"{found}.click()")
    await cdp.pump(settle)


async def set_field(cdp: CDP, name: str, value: str) -> None:
    """Change a Toxin Guide field the way React hears it: the native value setter, then input or change."""
    await cdp.js(
        f"(() => {{ const el = document.querySelector('.guide [name={name}]');"
        " const select = el instanceof HTMLSelectElement;"
        " const proto = select ? HTMLSelectElement.prototype : HTMLInputElement.prototype;"
        f" Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, {json.dumps(value)});"
        " el.dispatchEvent(new Event(select ? 'change' : 'input', { bubbles: true })); })()"
    )
    await cdp.pump(0.05)


async def guide_state(cdp: CDP, verdict: str, figure: str) -> dict:
    await cdp.until(f"document.querySelector('.guide .tg-verdict strong')?.textContent === {json.dumps(verdict)} && "
                    f"document.querySelector('.guide .tg-dose')?.textContent === {json.dumps(figure)}", 6)
    await cdp.pump(0.2)
    return await cdp.js(GUIDE_PROBE)


async def screenshot(cdp: CDP, path: Path) -> None:
    shot = await cdp.call("Page.captureScreenshot", format="png", captureBeyondViewport=False)
    path.write_bytes(base64.b64decode(shot["data"]))


async def download(cdp: CDP, folder: Path, pattern: str, limit_s: float = 8) -> Path:
    end = time.monotonic() + limit_s
    while not (done := [p for p in folder.glob(pattern) if p.stat().st_size]):
        if time.monotonic() > end:
            raise RuntimeError(f"no download matching {pattern} in {folder}")
        await cdp.pump(0.2)
    return done[0]


async def toxin_guide(cdp: CDP, name: str) -> dict:
    """Open the guide over the case on screen, check it agrees, then run the what-if checks."""
    await click(cdp, '[data-tab="care"]')
    await click_text(cdp, ".top-actions", "Toxin Guide", 0.3)
    want = EXPECTED[name]
    out = {"case": await guide_state(cdp, want["verdict"], want["guide"])}
    await screenshot(cdp, TMP / f"{name}-guide.png")
    for i, (fields, verdict, figure) in enumerate(WHAT_IF[name]):
        for field, value in fields.items():
            await set_field(cdp, field, value)
        out[f"whatIf{i}"] = await guide_state(cdp, verdict, figure)
    await screenshot(cdp, TMP / f"{name}-guide-whatif.png")
    await press_escape(cdp)
    if await cdp.js("!!document.querySelector('.guide')"):
        raise RuntimeError("Escape did not close the Toxin Guide")
    return out


def private_contact_issues(text: str) -> list[str]:
    # The public poison-control hotline is deliberately preserved in emergency instructions.
    return ["unmasked phone or token"] if any(m != "888-426-4435" for m in PHONE_OR_TOKEN.findall(text)) else []


async def audit_export(cdp: CDP, name: str, folder: Path) -> dict:
    await click(cdp, '[aria-label="Protocol Inspector"]')
    await click_text(cdp, ".drawer", "Export audit JSON")
    path = await download(cdp, folder, "pawline-audit-*.json")
    await screenshot(cdp, TMP / f"{name}-inspector.png")
    await click_text(cdp, ".drawer", "Close", 0.3)
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    # Server-side redaction: PINs and phone numbers are masked (the clinic record itself stays in the file).
    bad = [f"PIN {EXPECTED[name]['pin']}"] if re.search(rf"(?<![\d.]){EXPECTED[name]['pin']}(?![\d.])", raw) else []
    bad += private_contact_issues(raw)
    bad += [f"owner {n}" for n in EXPECTED[name]["owner"] if re.search(rf"\b{n}\b", raw, re.IGNORECASE)]
    version = json.loads((ROOT / "web/package.json").read_text())["version"]
    if data["schema"] != "pawline.audit/v1" or data["app"]["version"] != version or data["sbar"]["acuity"] != "RED":
        bad.append("unexpected audit content")
    timing = data.get("voiceTelemetry", {})
    if timing.get("heardOnlyRollbackCount") != 2 or timing.get("summary", {}).get("speechEndToFirstTokenMs", {}).get("count") != 2:
        bad.append("missing replay voice telemetry")
    if data["handoff"]["status"] != "vet_accepted" or data["handoff"]["revisionMatched"] is not True:
        bad.append(f"audit handoff {data['handoff']['status']}")
    return {"file": path.name, "bytes": len(raw), "frames": data["conversationRelay"]["framesSeen"], "bad": bad}


def check_sbar(name: str, path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    want = EXPECTED[name]
    bad = [f"private value {v}" for v in (want["pin"], *want["owner"]) if re.search(rf"\b{v}\b", text)]
    bad += private_contact_issues(text)
    bad += [f"missing {part!r}" for part in (want["sbar"], "Never induce emesis", "Merck", "**ETA:**", "## Timeline", "UTC", "p50 / p95")
            if part not in text]
    return {"file": path.name, "bytes": len(text.encode()), "bad": bad}


async def replay(cdp: CDP, app_url: str, name: str) -> dict:
    """One guided replay: every tab, the intake sheet (two entry points), its PDF, both exports and the guide."""
    folder = DOWNLOADS / name  # demo case numbers repeat, so each replay downloads to its own folder
    folder.mkdir(parents=True, exist_ok=True)
    await cdp.call("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(folder))
    await cdp.call("Page.navigate", url=f"{app_url}/?demo={CASES[name]}")
    await cdp.pump(1.0)
    out: dict = {}
    # Mid-replay, before the barge-in: Rev 1 is on screen (for Mochi, with the vet transfer still owed).
    await cdp.until("!!document.querySelector('[data-step=recheck].step-current')", DEMO_LIMIT_S)
    await cdp.pump(0.6)
    out["rev1"] = await capture(cdp, TMP / f"{name}-rev1.png")
    # Rev 2: the handoff tab, the vet still ringing. The journey must not check the handoff off yet.
    await cdp.until("!!document.querySelector('.transfer-bar[data-status=bridging]') && "
                    "document.querySelector('[data-tab=handoff]')?.getAttribute('aria-selected') === 'true'", DEMO_LIMIT_S)
    await cdp.pump(0.3)
    out["bridging"] = await capture(cdp, TMP / f"{name}-bridging.png")
    # The replay's last step: the simulated vet presses 1 (accepted, awaiting bridge confirmation).
    await cdp.until("!!document.querySelector('.transfer-bar[data-status=vet_accepted]')", DEMO_LIMIT_S)
    await cdp.pump(0.8)
    out["accepted"] = await capture(cdp, TMP / f"{name}-accepted.png")
    for tab in (*TAB_IDS, "care"):
        await click(cdp, f'[data-tab="{tab}"]')
        out[tab] = await capture(cdp, TMP / f"{name}-{tab}.png")
    await click(cdp, ".step-open")  # journey step 4
    out["sheet"] = await capture(cdp, TMP / f"{name}-sheet.png")
    out["pdfPages"] = await pdf_pages(cdp, TMP / f"{name}-sheet.pdf")
    await click_text(cdp, ".sheet-side", "Export SBAR (.md)")
    sbar_file = await download(cdp, folder, "pawline-sbar-*.md")
    out["sheetExported"] = await capture(cdp, TMP / f"{name}-sheet-exported.png")
    out["sbarExport"] = check_sbar(name, sbar_file)
    await press_escape(cdp)
    if await cdp.js("!!document.querySelector('.sheet-overlay')"):
        raise RuntimeError("Escape did not close the sheet preview")
    await click(cdp, '[data-tab="handoff"]')
    await click(cdp, ".sbar-open")  # the link on the SBAR card
    await cdp.until("!!document.querySelector('.sheet-overlay')", 3)
    await press_escape(cdp)
    out["auditExport"] = await audit_export(cdp, name, folder)
    out["guide"] = await toxin_guide(cdp, name)
    return out


async def relay_call(app_url: str, sim: bool, sid: str, *steps: dict) -> list[dict]:
    """Drive /ws/relay the way Twilio (or the browser line) does; return the frames of the last reply."""
    url = app_url.replace("http://", "ws://") + "/ws/relay" + ("?sim=1" if sim else "")
    async with websockets.connect(url) as ws:
        async def reply(until_end: bool) -> list[dict]:
            frames = []
            while True:
                frames.append(json.loads(await asyncio.wait_for(ws.recv(), 10)))
                f = frames[-1]
                if f["type"] == "end" or (f["type"] == "text" and f["last"] and not until_end):
                    return frames
        await ws.send(json.dumps({"type": "setup", "sessionId": "VX" + sid[-32:], "callSid": sid, "from": CALLER,
                                  "to": "pawline", "direction": "inbound", "customParameters": {}}))
        frames = await reply(False)
        for step in steps:
            await ws.send(json.dumps(step))
            if step["type"] == "prompt":
                frames = await reply(step.get("untilEnd", False))
        return frames


def prompt(text: str, until_end: bool = False) -> dict:
    return {"type": "prompt", "voicePrompt": text, "lang": "en-US", "last": True, "untilEnd": until_end}


async def watch_live(cdp: CDP, app_url: str) -> dict:
    """Watch Live Calls, then a phone call with Twilio's transfer webhooks, while a simulator call is ignored."""
    out: dict = {}
    await cdp.call("Page.navigate", url=app_url + "/")
    await cdp.pump(1.5)
    await click_text(cdp, ".voice", "Watch Live Calls", 1.0)
    await relay_call(app_url, True, "SIM-ignored-while-watching", prompt("My 10 kg dog ate a bar of milk chocolate"))
    await cdp.pump(1.0)
    out["listening"] = await capture(cdp, TMP / "watch-listening.png")

    end = (await relay_call(
        app_url, False, PHONE_SID,
        prompt("My 10 kg dog got one 800 mg ibuprofen tablet"),
        {"type": "interrupt", "utteranceUntilInterrupt": "One 800", "durationUntilInterruptMs": 900},
        prompt("Wait, he actually ate three 800 mg ibuprofen tablets", until_end=True),
    ))[-1]
    twiml = httpx.post(f"{app_url}/twiml/handoff", data={"CallSid": PHONE_SID, "HandoffData": end["handoffData"]}).text
    urls = {k: v.replace("&amp;", "&") for k, v in re.findall(r'(action|url)="(http://[^"]+/twilio/[^"]+)"', twiml)}
    whisper = httpx.post(urls["url"], data={"ParentCallSid": PHONE_SID}).text
    await cdp.pump(1.0)
    out["bridging"] = await capture(cdp, TMP / "watch-bridging.png")
    respond = re.search(r'action="([^"]+)"', whisper).group(1).replace("&amp;", "&")
    answer = httpx.post(respond, data={"Digits": "1"}).text
    await cdp.pump(1.0)
    out["accepted"] = await capture(cdp, TMP / "watch-accepted.png")
    closing = httpx.post(urls["action"], data={"DialCallStatus": "completed", "DialBridged": "true"}).text
    await cdp.pump(1.0)
    out["completed"] = await capture(cdp, TMP / "watch-completed.png")
    out["twiml"] = {"handoff": twiml, "whisper": whisper, "answer": answer, "closing": closing}
    await click_text(cdp, ".voice", "Stop Watching", 0.5)
    return out


async def red_flag(cdp: CDP, app_url: str) -> dict:
    """A simulator call with a seizure and no weight, then the one-click "Vet presses 1" button."""
    out: dict = {}
    await click_text(cdp, ".voice", "Answer Line (Demo)", 1.5)
    await click(cdp, '[data-tab="transcript"]', 0.3)
    await cdp.js(
        "(() => { const el = document.querySelector('.t-input input');"
        " Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el,"
        " 'My dog ate dark chocolate and is having a seizure'); el.dispatchEvent(new Event('input', { bubbles: true })); })()"
    )
    await cdp.pump(0.2)
    await click(cdp, ".t-input .btn-send", 0.5)
    await cdp.until("!!document.querySelector('.transfer-bar[data-status=bridging]')", 8)
    await click(cdp, '[data-tab="care"]', 0.5)
    out["bridging"] = await capture(cdp, TMP / "redflag-bridging.png")
    await click(cdp, ".transfer-bar button", 0.2)
    await cdp.until("!!document.querySelector('.transfer-bar[data-status=vet_accepted]')", 8)
    await cdp.pump(0.5)
    out["accepted"] = await capture(cdp, TMP / "redflag-accepted.png")
    await click(cdp, '[data-tab="handoff"]', 0.6)
    out["handoffTab"] = await capture(cdp, TMP / "redflag-handoff.png")
    return out


async def drive(app_url: str, chrome_port: int) -> dict:
    version = httpx.get(f"http://127.0.0.1:{chrome_port}/json/version", timeout=5).json()
    targets = httpx.get(f"http://127.0.0.1:{chrome_port}/json/list", timeout=5).json()
    page = next(t for t in targets if t["type"] == "page")
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=50_000_000) as ws:
        cdp = CDP(ws)
        for domain in ("Page", "Runtime", "Log", "Network"):
            await cdp.call(f"{domain}.enable")
        await cdp.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)
        report: dict = {"browser": version.get("Browser"), "health": httpx.get(f"{app_url}/api/health", timeout=5).json()}
        await cdp.call("Page.navigate", url=app_url + "/")
        await cdp.pump(3.0)
        report["idle"] = await capture(cdp, TMP / "idle.png")
        for name in CASES:
            report[name] = await replay(cdp, app_url, name)
        report["watch"] = await watch_live(cdp, app_url)
        report["redFlag"] = await red_flag(cdp, app_url)
        report["httpResponses"] = cdp.responses
        report["errors"] = cdp.errors
        return report


def handoff_step(probe: dict) -> str:
    return next((j.split(":")[1] for j in probe["journey"] if j.startswith("handoff:")), "")


def transfer_problems(report: dict) -> list[str]:
    """Nothing is checked off before the vet accepts, and a phone caller never sees or hears a demo clinic."""
    bad = []
    checks = [(f"{c}/bridging", report[c]["bridging"], "current", "Bridging (Whispering Rev 2 to Vet)") for c in CASES]
    checks += [(f"{c}/accepted", report[c]["accepted"], "current", "Vet Pressed 1 · Bridging to Owner") for c in CASES]
    checks += [
        ("watch/bridging", report["watch"]["bridging"], "current", "Bridging (Whispering Rev 2 to Vet)"),
        ("watch/accepted", report["watch"]["accepted"], "current", "Vet Pressed 1 · Bridging to Owner"),
        ("watch/completed", report["watch"]["completed"], "done", "Transfer completed · bridge confirmed"),
        ("redFlag/bridging", report["redFlag"]["bridging"], "current", "Bridging (Whispering red flag to Vet)"),
        ("redFlag/accepted", report["redFlag"]["accepted"], "current", "Vet Pressed 1 · Bridging to Owner"),
    ]
    for name, probe, state, label in checks:
        if handoff_step(probe) != state or probe["transfer"] != label:
            bad.append(f"{name}: handoff {handoff_step(probe)!r}, transfer {probe['transfer']!r}")
    for name in ("listening", "bridging", "accepted", "completed"):
        probe = report["watch"][name]
        leaked = [t for t in DEMO_CLINIC_TEXT if t in (probe["erText"] or "")]
        if leaked or probe["vetButton"]:
            bad.append(f"watch/{name}: demo clinic {leaked} or vet button {probe['vetButton']!r} on a phone call")
    listening = report["watch"]["listening"]
    if "Listening for live Twilio PSTN calls" not in (listening["watchNote"] or "") or listening["transfer"] or \
            "Listening for live Twilio PSTN calls" not in (listening["title"] or ""):
        bad.append(f"watch: the simulator showed, or no listening state: {listening['title']!r}")
    if report["watch"]["accepted"]["directory"] != "none" or "240" not in (report["watch"]["accepted"]["dose"] or ""):
        bad.append(f"watch: phone case {report['watch']['accepted']['directory']} {report['watch']['accepted']['dose']}")
    twiml = report["watch"]["twiml"]
    if "<Gather input=\"dtmf\" numDigits=\"1\"" not in twiml["whisper"] or not twiml["answer"].endswith("<Response/>") \
            or "couldn" in twiml["closing"] or "Thank you" not in twiml["closing"]:
        bad.append("watch: unexpected transfer TwiML")
    red = report["redFlag"]["bridging"]
    if "needs a vet now" not in (red["title"] or "") or "weigh" in (red["title"] or ""):
        bad.append(f"redFlag: hero {red['title']!r}")
    idle = report["idle"]
    for label in ("Answer Line (Demo)", "Via Twilio", "Watch Live Calls"):
        if label not in idle["buttons"]:
            bad.append(f"idle: no {label!r} button")
    if idle["directory"] != "demo" or "Seattle 555 (Simulated Hold)" not in (idle["erText"] or ""):
        bad.append("idle: demo directory not labelled")
    return bad


def problems(report: dict) -> list[str]:
    bad = transfer_problems(report)
    pages = ("rev1", "bridging", "accepted", *TAB_IDS, "care", "sheet", "sheetExported")
    states = {"idle": report["idle"], **{f"{c}/{k}": report[c][k] for c in CASES for k in pages},
              **{f"watch/{k}": report["watch"][k] for k in ("listening", "bridging", "accepted", "completed")},
              **{f"redFlag/{k}": report["redFlag"][k] for k in ("bridging", "accepted", "handoffTab")}}
    for name, probe in states.items():
        if probe["scrollWidth"] > 1280 or probe["scrollHeight"] > 800 or any(probe[k] for k in PROBLEMS):
            bad.append(name)
    bad += [f"{c}: sheet printed on {report[c]['pdfPages']} pages" for c in CASES if report[c]["pdfPages"] != 1]
    if "OS Voice: Off" not in report["idle"]["osVoice"]:
        bad.append("OS voice is not off by default")
    for c in CASES:
        r, want = report[c], EXPECTED[c]
        if r["accepted"]["heardRollbacks"] != 2 or not all(v.endswith(" ms") for v in r["accepted"]["latency"].values()):
            bad.append(f"{c}: timings or heard-only rollbacks missing from console")
        if "p50 / p95" not in (r["sheet"]["printLatency"] or ""):
            bad.append(f"{c}: missing intake footer percentiles")
        if want["dose"] and want["dose"] not in (r["care"]["dose"] or ""):
            bad.append(f"{c}: dose shows {r['care']['dose']}")
        if not (r["sheet"]["acuity"] or "").startswith(want["verdict"]):
            bad.append(f"{c}: sheet acuity {r['sheet']['acuity']}")
        bad += [f"{c}: {kind} {issue}" for kind in ("sbarExport", "auditExport") for issue in r[kind]["bad"]]
        for step, g in r["guide"].items():
            if g["rows"] != 12 or g["clipped"] or g["outside"]:
                bad.append(f"{c}: guide {step} {g}")
    bad += report["errors"]
    live = report["watch"]["accepted"]
    if live["heardRollbacks"] != 1 or not live["latency"].get("bargeInCutoverMs", "").endswith(" ms"):
        bad.append("watch: missing live cutover telemetry")
    return bad


async def close_browser(chrome_port: int) -> None:
    """Ask Chrome to quit over DevTools, so it takes its own child processes with it."""
    version = httpx.get(f"http://127.0.0.1:{chrome_port}/json/version", timeout=5).json()
    async with websockets.connect(version["webSocketDebuggerUrl"]) as ws:
        await ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
        await ws.recv()


def main() -> int:
    if not (ROOT / "web" / "dist" / "index.html").exists():
        print("web/dist missing: run `cd web && npm run build` first", file=sys.stderr)
        return 1
    port = int(os.environ.get("CAPTURE_PORT") or free_port())
    ensure_free(port)
    TMP.mkdir(parents=True, exist_ok=True)
    DOCS.mkdir(exist_ok=True)
    chrome_port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith(PRIVATE_ENV)}
    # The vet line only shapes TwiML for the phone leg; nothing is dialed and no Twilio credentials exist here.
    env |= {"PAWLINE_DB_PATH": str(TMP / "capture.db"), "LLM_PROVIDER": "mock", "ER_VET_NUMBER": VET_LINE}
    server = subprocess.Popen(
        [str(ROOT / ".venv" / "bin" / "uvicorn"), "server.main:app", "--host", "127.0.0.1", "--port", str(port),
         "--workers", "1", "--log-level", "warning"],
        cwd=ROOT, env=env,
    )
    print(f"server pid {server.pid} on 127.0.0.1:{port}", file=sys.stderr)
    chrome = None
    try:
        wait_http(f"http://127.0.0.1:{port}/api/health")
        chrome = subprocess.Popen(
            [CHROME, "--headless=new", f"--remote-debugging-port={chrome_port}", f"--user-data-dir={PROFILE}",
             "--window-size=1280,800", "--mute-audio", "--hide-scrollbars", "--no-first-run",
             "--no-default-browser-check", "--disable-extensions", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        wait_http(f"http://127.0.0.1:{chrome_port}/json/version")
        report = asyncio.run(drive(f"http://127.0.0.1:{port}", chrome_port))
        # copyfile, not copy: a scratch volume's permission bits must not end up in git.
        shutil.copyfile(TMP / "idle.png", DOCS / "screenshot-idle.png")
        shutil.copyfile(TMP / "biscuit-care.png", DOCS / "screenshot-console.png")
        shutil.copyfile(TMP / "mochi-sheet-exported.png", DOCS / "screenshot-sbar.png")
        shutil.copyfile(TMP / "biscuit-guide.png", DOCS / "screenshot-toxin-guide.png")
        shutil.copyfile(TMP / "biscuit-bridging.png", DOCS / "screenshot-handoff.png")
        shutil.copyfile(TMP / "watch-accepted.png", DOCS / "screenshot-live.png")
        if TAB_SHOTS_DIR:
            Path(TAB_SHOTS_DIR).mkdir(parents=True, exist_ok=True)
            for f in (*TMP.glob("*.png"), *TMP.glob("*.pdf")):
                shutil.copyfile(f, Path(TAB_SHOTS_DIR) / f.name)
            for f in DOWNLOADS.glob("*/*"):
                shutil.copyfile(f, Path(TAB_SHOTS_DIR) / f"{f.parent.name}-{f.name}")
        print(json.dumps(report, indent=1, ensure_ascii=False))
        bad = problems(report)
        if bad:
            print("problems:\n  " + "\n  ".join(bad), file=sys.stderr)
        return 1 if bad else 0
    finally:
        # Stop only the two processes started here: Chrome over DevTools, the server by its PID.
        if chrome:
            try:
                asyncio.run(close_browser(chrome_port))
                chrome.wait(timeout=10)
            except Exception:
                chrome.terminate()
                chrome.wait(timeout=10)
        server.terminate()
        server.wait(timeout=10)
        shutil.rmtree(PROFILE, ignore_errors=True)
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
