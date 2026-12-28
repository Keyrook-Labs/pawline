"""Capture 1280×800 console screenshots (idle + autoplayed Rev 2 / handoff) with headless Chrome.

The Rev 2 shot is the `?demo=1` end state seen from the Care & ER Map tab, which fits without scrolling.
It then opens the Live Transcript, SMS & Vet Handoff and Audit Log tabs and probes each one; set
TAB_SHOTS_DIR to keep those extra screenshots.

Starts uvicorn on a free port with a throwaway SQLite DB, drives Chrome over the DevTools
protocol, checks for horizontal overflow and clipped clinic names, then stops everything
and deletes the temp files. Set CAPTURE_TMP_DIR to keep those temp files off the system disk.

    .venv/bin/python scripts/capture_screenshots.py
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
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
CHROME = os.environ.get("CHROME_BIN", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
ACTIVE_WAIT_S = float(os.environ.get("ACTIVE_WAIT_S", "30"))
# Optional: also keep per-tab screenshots (transcript, SMS & vet handoff, audit log) for visual review.
TAB_SHOTS_DIR = os.environ.get("TAB_SHOTS_DIR")
TAB_IDS = ("transcript", "handoff", "audit")

LAYOUT_PROBE = r"""
(() => {
  const vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
  const out = { scrollWidth: document.documentElement.scrollWidth, scrollHeight: document.documentElement.scrollHeight, vw, vh,
                offscreen: [], clipped: [], overflowing: [], errors: window.__errors || [] };
  for (const el of document.querySelectorAll('.app *')) {
    if (el.closest('.drawer')) continue;
    const r = el.getBoundingClientRect();
    const scrolled = el.closest('.t-list, .phone-thread, .whisper-body, .audit-card');
    if (r.width && (r.right > vw + 0.5 || (!scrolled && r.bottom > vh + 0.5))) out.offscreen.push(String(el.className || el.tagName));
  }
  const clipSel = '.clinic-name, .section-head h2, .btn, .status-pill, .soft-pill, .tab, .map-pin, .disclaimer, .hero-title, '
    + '.capsule-text, .pin-status, .toggle, .crumbs, .case-title, .delta, .band-label, .clinic-wait, .tag, '
    + '.sbar-case, .sbar-row dd p, .sbar-row dt, .sbar-flags li, .section-sub';
  for (const el of document.querySelectorAll(clipSel)) {
    if (el.scrollWidth > el.clientWidth + 1) out.clipped.push(String(el.className) + ': ' + el.textContent);
  }
  // Fixed-height planes must fit without hidden scrolling at 1280x800.
  for (const el of document.querySelectorAll('.rail, .tab-panel')) {
    if (el.scrollHeight > el.clientHeight + 1) out.overflowing.push(`${el.className} ${el.scrollHeight}>${el.clientHeight}`);
  }
  out.tab = document.querySelector('.tab-on')?.textContent;
  out.dose = document.querySelector('[data-testid="dose"]')?.textContent;
  out.title = document.querySelector('.hero-title')?.textContent;
  out.status = document.querySelector('.status-pill')?.textContent;
  out.handoff = !!document.querySelector('.line-handoff, .handoff-on');
  out.rolled = document.querySelectorAll('del.rolled').length;
  out.osVoice = document.querySelector('.toggle')?.textContent;
  out.sbar = document.querySelector('.sbar-case')?.textContent;
  return out;
})()
"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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
    def __init__(self, ws):
        self.ws = ws
        self.n = 0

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


async def capture(cdp: CDP, path: Path) -> dict:
    probe = await cdp.call("Runtime.evaluate", expression=LAYOUT_PROBE, returnByValue=True)
    shot = await cdp.call("Page.captureScreenshot", format="png", captureBeyondViewport=False)
    path.write_bytes(base64.b64decode(shot["data"]))
    return probe["result"]["value"]


async def shoot(cdp: CDP, url: str, wait_s: float, path: Path) -> dict:
    await cdp.call("Page.navigate", url=url)
    await asyncio.sleep(wait_s)
    return await capture(cdp, path)


async def open_tab(cdp: CDP, tab: str, path: Path) -> dict:
    await cdp.call("Runtime.evaluate", expression=f"document.querySelector('[data-tab=\"{tab}\"]')?.click()")
    await asyncio.sleep(0.8)
    return await capture(cdp, path)


async def drive(app_url: str, chrome_port: int) -> dict:
    version = httpx.get(f"http://127.0.0.1:{chrome_port}/json/version", timeout=5).json()
    targets = httpx.get(f"http://127.0.0.1:{chrome_port}/json/list", timeout=5).json()
    page = next(t for t in targets if t["type"] == "page")
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=50_000_000) as ws:
        cdp = CDP(ws)
        await cdp.call("Page.enable")
        await cdp.call("Runtime.enable")
        await cdp.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)
        await cdp.call(
            "Page.addScriptToEvaluateOnNewDocument",
            source="window.__errors=[];addEventListener('error',e=>window.__errors.push(String(e.message)));"
            "addEventListener('unhandledrejection',e=>window.__errors.push(String(e.reason)));",
        )
        idle = await shoot(cdp, app_url + "/", 3.0, TMP / "idle.png")
        await cdp.call("Page.navigate", url=app_url + "/?demo=1")
        await asyncio.sleep(ACTIVE_WAIT_S)
        active = await open_tab(cdp, "care", TMP / "active.png")
        tabs = {tab: await open_tab(cdp, tab, TMP / f"tab-{tab}.png") for tab in TAB_IDS}
        return {"browser": version.get("Browser"), "idle": idle, "active": active, **tabs}


def main() -> int:
    if not (ROOT / "web" / "dist" / "index.html").exists():
        print("web/dist missing: run `cd web && npm run build` first", file=sys.stderr)
        return 1
    TMP.mkdir(parents=True, exist_ok=True)
    DOCS.mkdir(exist_ok=True)
    port, chrome_port = free_port(), free_port()
    env = {**os.environ, "PAWLINE_DB_PATH": str(TMP / "capture.db"), "LLM_PROVIDER": "mock"}
    server = subprocess.Popen(
        [str(ROOT / ".venv" / "bin" / "uvicorn"), "server.main:app", "--host", "127.0.0.1", "--port", str(port),
         "--workers", "1", "--log-level", "warning"],
        cwd=ROOT, env=env,
    )
    chrome = None
    try:
        wait_http(f"http://127.0.0.1:{port}/api/health")
        chrome = subprocess.Popen(
            [CHROME, "--headless=new", f"--remote-debugging-port={chrome_port}", f"--user-data-dir={TMP / 'chrome'}",
             "--window-size=1280,800", "--mute-audio", "--hide-scrollbars", "--no-first-run",
             "--no-default-browser-check", "--disable-extensions", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        wait_http(f"http://127.0.0.1:{chrome_port}/json/version")
        report = asyncio.run(drive(f"http://127.0.0.1:{port}", chrome_port))
        # copyfile, not copy: a scratch volume's permission bits must not end up in git.
        shutil.copyfile(TMP / "idle.png", DOCS / "screenshot-idle.png")
        shutil.copyfile(TMP / "active.png", DOCS / "screenshot-console.png")
        if TAB_SHOTS_DIR:
            Path(TAB_SHOTS_DIR).mkdir(parents=True, exist_ok=True)
            for tab in TAB_IDS:
                shutil.copyfile(TMP / f"tab-{tab}.png", Path(TAB_SHOTS_DIR) / f"tab-{tab}.png")
        print(json.dumps(report, indent=2))
        bad = [k for k in ("idle", "active", *TAB_IDS) if report[k]["scrollWidth"] > 1280 or report[k]["offscreen"]
               or report[k]["clipped"] or report[k]["overflowing"] or report[k]["errors"]]
        if bad:
            print(f"layout problems in: {', '.join(bad)}", file=sys.stderr)
        return 1 if bad else 0
    finally:
        if chrome:
            chrome.terminate()
            chrome.wait(timeout=10)
        server.terminate()
        server.wait(timeout=10)
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
