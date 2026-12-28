"""Capture the 1280×800 README screenshots with headless Chrome and verify the layout.

Runs the real backend (serving web/dist) with a throwaway SQLite DB and drives Chrome over the DevTools
protocol:

    docs/screenshot-idle.png     idle console
    docs/screenshot-console.png  ?demo=1 end state (Biscuit · dog · chocolate), Care & ER Map tab
    docs/screenshot-sbar.png     ?demo=2 end state (Mochi · cat · Easter lily), 1-page ER intake sheet preview

It also opens every tab and both intake sheets, prints each sheet to PDF to prove it is one page, and fails on
clipping, overlap, overflow, any console error or exception, and any HTTP 4xx/5xx.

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
# Screenshots must never reach a real provider, whatever the shell exports.
PRIVATE_ENV = ("TWILIO_", "ANTHROPIC_", "OPENAI_", "CONSOLE_API_KEY", "PUBLIC_BASE_URL", "ER_VET_NUMBER")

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
    + '.ip-trail td, .ip-acuity, .ip-patient, .sheet-side';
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
  const groups = ['.topnav > *', '.crumbs > *', '.journey .step-body', '.hero-head > *', '.sheet-stage > *',
                  '.ip-page > *', '.care-side > *', '.ip-acuity > *'];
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
  out.osVoice = document.querySelector('.toggle')?.textContent;
  out.acuity = sheet?.querySelector('.ip-code')?.textContent;
  out.eta = sheet?.querySelector('.ip-eta strong')?.textContent;
  return out;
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


async def replay(cdp: CDP, app_url: str, name: str) -> dict:
    """One guided replay: every tab, the intake sheet (two entry points) and its PDF."""
    await cdp.call("Page.navigate", url=f"{app_url}/?demo={CASES[name]}")
    await cdp.pump(1.0)
    out: dict = {}
    # Mid-replay, before the barge-in: Rev 1 is on screen (for Mochi, with the vet transfer still owed).
    await cdp.until("!!document.querySelector('[data-step=recheck].step-current')", DEMO_LIMIT_S)
    await cdp.pump(0.6)
    out["rev1"] = await capture(cdp, TMP / f"{name}-rev1.png")
    # The script's last step shows the handoff tab once Rev 2 and the vet transfer are on screen.
    await cdp.until("!!document.querySelector('[data-step=handoff].step-done') && "
                    "document.querySelector('[data-tab=handoff]')?.getAttribute('aria-selected') === 'true'", DEMO_LIMIT_S)
    await cdp.pump(0.8)
    for tab in (*TAB_IDS, "care"):
        await click(cdp, f'[data-tab="{tab}"]')
        out[tab] = await capture(cdp, TMP / f"{name}-{tab}.png")
    await click(cdp, ".step-open")  # journey step 4
    out["sheet"] = await capture(cdp, TMP / f"{name}-sheet.png")
    out["pdfPages"] = await pdf_pages(cdp, TMP / f"{name}-sheet.pdf")
    await press_escape(cdp)
    if await cdp.js("!!document.querySelector('.sheet-overlay')"):
        raise RuntimeError("Escape did not close the sheet preview")
    await click(cdp, '[data-tab="handoff"]')
    await click(cdp, ".sbar-open")  # the link on the SBAR card
    await cdp.until("!!document.querySelector('.sheet-overlay')", 3)
    await press_escape(cdp)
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
        report["httpResponses"] = cdp.responses
        report["errors"] = cdp.errors
        return report


def problems(report: dict) -> list[str]:
    bad = []
    states = {"idle": report["idle"], **{f"{c}/{k}": v for c in CASES for k, v in report[c].items() if k != "pdfPages"}}
    for name, probe in states.items():
        if probe["scrollWidth"] > 1280 or probe["scrollHeight"] > 800 or any(probe[k] for k in PROBLEMS):
            bad.append(name)
    bad += [f"{c}: sheet printed on {report[c]['pdfPages']} pages" for c in CASES if report[c]["pdfPages"] != 1]
    bad += report["errors"]
    return bad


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
    env |= {"PAWLINE_DB_PATH": str(TMP / "capture.db"), "LLM_PROVIDER": "mock"}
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
        shutil.copyfile(TMP / "mochi-sheet.png", DOCS / "screenshot-sbar.png")
        if TAB_SHOTS_DIR:
            Path(TAB_SHOTS_DIR).mkdir(parents=True, exist_ok=True)
            for f in (*TMP.glob("*.png"), *TMP.glob("*.pdf")):
                shutil.copyfile(f, Path(TAB_SHOTS_DIR) / f.name)
        print(json.dumps(report, indent=1, ensure_ascii=False))
        bad = problems(report)
        if bad:
            print("problems:\n  " + "\n  ".join(bad), file=sys.stderr)
        return 1 if bad else 0
    finally:
        # Stop only the two processes started here.
        if chrome:
            chrome.terminate()
            chrome.wait(timeout=10)
        server.terminate()
        server.wait(timeout=10)
        shutil.rmtree(PROFILE, ignore_errors=True)
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
