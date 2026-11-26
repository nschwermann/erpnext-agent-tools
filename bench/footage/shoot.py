"""Screenshots of the benchmark site's Desk at 1400x763, for the demo video (same size as demo/video/shots/).

    uv run --no-project --with websocket-client python bench/footage/shoot.py <chromium binary>

It drives a headless Chromium over the DevTools protocol against loadtest.localhost:8082 only, logged in
as the local Administrator. Run it after a trial (bench/footage/trial_demo.py), while the run's proposals
are still pending. Writes bench/footage/shots/*.jpg.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websocket

SITE = "http://loadtest.localhost:8082"
OUT = Path(__file__).parent / "shots"
W, H, PORT = 1400, 763, 9333
TIER_GROUP = "_group_by=" + urllib.request.quote(json.dumps(["`tabAgent Proposal`.`tier`", None, "count"]))
NOT_BULK = "tier=" + urllib.request.quote(json.dumps(["!=", "Bulk"]))


class Page:
    def __init__(self, ws_url: str):
        self.ws, self.n = websocket.create_connection(ws_url, timeout=60), 0

    def send(self, method: str, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    def js(self, expr: str):
        return self.send("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True).get("result", {}).get("value")

    def go(self, path: str, settle: float = 3.0):
        self.send("Page.navigate", url=SITE + path)
        time.sleep(settle)

    def shot(self, name: str):
        self.js("document.activeElement && document.activeElement.blur()")
        data = self.send("Page.captureScreenshot", format="jpeg", quality=92)["data"]
        (OUT / name).write_bytes(base64.b64decode(data))
        print(f"  {name}")


def reset() -> None:
    """Forget the list and report settings Desk saved for Administrator on this site (grouping, columns)."""
    dc = ["docker", "compose", "-f", str(Path(__file__).parents[2] / "docker/compose.yml"), "exec", "-T", "backend",
          "bench", "--site", "loadtest.localhost"]
    sql = "DELETE FROM __UserSettings WHERE user = 'Administrator' AND doctype IN ('Agent Proposal', 'Agent Action Log');\n"
    subprocess.run([*dc, "mariadb"], input=sql, text=True, check=True, capture_output=True)
    subprocess.run([*dc, "clear-cache"], check=True, capture_output=True)


def main(chromium: str) -> None:
    OUT.mkdir(exist_ok=True)
    reset()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        proc = subprocess.Popen([chromium, f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
                                 f"--window-size={W},{H}", "--hide-scrollbars", f"--remote-allow-origins=http://127.0.0.1:{PORT}", "about:blank"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                try:
                    targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json"))
                    break
                except OSError:
                    time.sleep(0.2)
            page = Page(next(t for t in targets if t["type"] == "page")["webSocketDebuggerUrl"])
            page.send("Page.enable")
            page.send("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
            page.go("/login", 2)
            status = page.js("fetch('/api/method/login', {method: 'POST', headers: {'Content-Type': 'application/json'},"
                             " body: JSON.stringify({usr: 'Administrator', pwd: 'admin'})}).then(r => r.status)")
            if status != 200:
                raise SystemExit(f"login failed: {status}")

            page.go("/desk/agent-proposal/view/report?status=Pending", 4)
            page.shot("bench-proposals-report.jpg")
            page.go(f"/desk/agent-proposal/view/report?status=Pending&{NOT_BULK}", 4)
            page.shot("bench-proposals-review-hold.jpg")
            page.go("/desk/agent-proposal?status=Pending&tier=Hold", 4)
            page.shot("bench-hold-list.jpg")
            holds = page.js("frappe.db.get_list('Agent Proposal', {filters: {status: 'Pending', tier: 'Hold'}, pluck: 'name'})")
            for i, name in enumerate(holds or [], 1):
                page.go(f"/desk/agent-proposal/{name}", 4)
                page.shot(f"bench-hold-{i}-preview.jpg")
                page.js("document.querySelector('[data-fieldname=\"sb_why\"]').scrollIntoView({block: 'start'}); window.scrollBy(0, -60)")
                time.sleep(1)
                page.shot(f"bench-hold-{i}-why.jpg")
                page.js("[...document.querySelectorAll('.section-head')].find(e => e.textContent.trim().startsWith('Payload')).click()")
                time.sleep(1)
                page.js("document.querySelector('[data-fieldname=\"payload\"]').scrollIntoView({block: 'start'}); window.scrollBy(0, -60)")
                time.sleep(1)
                page.shot(f"bench-hold-{i}-evidence.jpg")
            page.go("/desk/agent-action-log", 4)
            page.shot("bench-action-log.jpg")
            # Grouped views last: Desk keeps the grouping in the user's settings (reset() clears it).
            page.go(f"/desk/agent-proposal/view/report?status=Pending&{TIER_GROUP}", 4)
            page.shot("bench-proposals-by-tier.jpg")
            page.go(f"/desk/agent-action-log/view/report?_group_by="
                    + urllib.request.quote(json.dumps(["`tabAgent Action Log`.`tool`", None, "count"])), 4)
            page.shot("bench-action-log-by-tool.jpg")
        finally:
            proc.terminate()
            proc.wait()
            reset()


if __name__ == "__main__":
    main(sys.argv[1])
