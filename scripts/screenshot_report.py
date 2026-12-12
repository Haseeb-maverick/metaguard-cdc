"""Regenerate docs/img/report.png: the HTML report of examples/cdc_bugs.

    python scripts/screenshot_report.py [--chrome PATH] [--width 1200] [--findings 4]

Runs `metaguard analyze --expand` on examples/cdc_bugs, keeps the header, summary cards,
clock-domain section and the first N findings (the first error opened), and photographs
that with headless Chrome or Edge. Needs Yosys on PATH and nothing beyond the standard
library: Chrome first prints the laid-out page with --dump-dom so the content height can be
read, then takes the screenshot with the window set to exactly that height.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from metaguard.cli import main as metaguard  # noqa: E402

BROWSERS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]

# Trim the page to the screenshot, then record the content height for the measuring pass.
TRIM = """<style>html,body{{background:#f7f8fb}} main{{padding-bottom:16px}}</style>
<script>
(function(){{
  var shown = 0;
  document.querySelectorAll('details.g').forEach(function(d){{
    if (d.style.display === 'none') return;
    if (++shown > {n}) d.style.display = 'none';
  }});
  var list = document.querySelectorAll('details.g'), last = list[list.length - 1], el = last;
  while (el && el.nextElementSibling) {{ el = el.nextElementSibling; if (el.tagName !== 'SCRIPT') el.style.display = 'none'; }}
  document.body.setAttribute('data-h', Math.ceil(document.querySelector('main').getBoundingClientRect().bottom));
}})();
</script></body>"""


def find_browser(given: str | None) -> str:
    for c in [given, *BROWSERS, shutil.which("chrome"), shutil.which("google-chrome"),
              shutil.which("chromium"), shutil.which("msedge")]:
        if c and os.path.exists(c):
            return c
    sys.exit("no Chrome/Edge found; pass --chrome PATH")


def browser(exe: str, profile: str, width: int, height: int, *args: str) -> str:
    cmd = [exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
           "--force-device-scale-factor=1", f"--user-data-dir={profile}",
           f"--window-size={width},{height}", *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120, check=True).stdout


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--chrome", help="path to chrome.exe / msedge.exe")
    ap.add_argument("--width", type=int, default=1200)
    ap.add_argument("--findings", type=int, default=4)
    ap.add_argument("--out", default=str(ROOT / "docs" / "img" / "report.png"))
    args = ap.parse_args()
    exe = find_browser(args.chrome)
    ex = ROOT / "examples" / "cdc_bugs"
    with tempfile.TemporaryDirectory(prefix="mg_shot_") as tmp:
        with contextlib.redirect_stdout(io.StringIO()):
            metaguard(["analyze", str(ex / "cdc_bugs.v"), "-t", "cdc_bugs",
                       "-c", str(ex / "metaguard.yaml"), "-o", tmp, "--expand",
                       "--fail-on", "never"])
        page = Path(tmp, "report.html").read_text(encoding="utf-8")
        if "Users" in page or "/home/" in page:
            sys.exit("report contains a local path; not taking the screenshot")
        assert page.rstrip().endswith("</body></html>")
        page = page[:page.rindex("</body>")] + TRIM.format(n=args.findings) + "</html>"
        html_path = Path(tmp, "shot.html")
        html_path.write_text(page, encoding="utf-8")
        url = html_path.as_uri()
        profile = os.path.join(tmp, "profile")
        dom = browser(exe, profile, args.width, 2000, "--dump-dom", url)
        m = re.search(r'data-h="(\d+)"', dom)
        if not m:
            sys.exit("could not measure the page height")
        height = int(m.group(1))
        out = os.path.abspath(args.out)
        browser(exe, profile, args.width, height, f"--screenshot={out}", url)
    with open(out, "rb") as fh:
        w, h = struct.unpack(">II", fh.read(24)[16:24])
    print(f"wrote {out} ({w}x{h})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
