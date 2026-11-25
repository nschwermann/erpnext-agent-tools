"""Render the migration demo video: title, QBO screenshots, replayed terminal, ERPNext screenshots.

Frames are drawn with Pillow and piped to ffmpeg as raw RGB, so nothing piles up on disk.
Usage (from the repo root):
  uv run --no-project --with pillow python demo/video/render.py docs/media/migration-demo.mp4

Inputs, next to this file: shots/*.jpg (1400x763 browser screenshots) and migration.cast.json
(the terminal recording, made with record.py: `python demo/video/record.py demo/video/migration.cast.json
env NO_PAUSE=1 demo/migrate-demo.sh`). Add scenes by adding screenshots and slide() calls below.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1920, 1080, 30
HERE = Path(__file__).resolve().parent
D = HERE / "shots"
OUT = sys.argv[1]
SANS = "/System/Library/Fonts/SFNS.ttf"
MONO = "/System/Library/Fonts/Menlo.ttc"
BG = (15, 23, 42)
BAR = (17, 24, 39)
ACCENT = (251, 146, 60)
WHITE, MUTED = (241, 245, 249), (148, 163, 184)


def font(path, size):
    return ImageFont.truetype(path, size)


F_TITLE, F_SUB, F_CAP, F_CAP2, F_SMALL = font(SANS, 84), font(SANS, 44), font(SANS, 40), font(SANS, 30), font(SANS, 28)
F_MONO = font(MONO, 25)

ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                       "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
                       "-preset", "medium", "-movflags", "+faststart", OUT], stdin=subprocess.PIPE)
last: Image.Image | None = None
frame_count = 0


def emit(img: Image.Image, seconds: float):
    global last, frame_count
    data = img.convert("RGB").tobytes()
    for _ in range(max(1, round(seconds * FPS))):
        ff.stdin.write(data)
        frame_count += 1
    last = img


def fade_to(img: Image.Image, seconds: float = 0.45):
    global frame_count
    if last is not None:
        n = round(seconds * FPS)
        a, b = last.convert("RGB"), img.convert("RGB")
        for i in range(1, n + 1):
            ff.stdin.write(Image.blend(a, b, i / n).tobytes())
            frame_count += 1


def centered(draw, y, text, f, fill):
    w = draw.textlength(text, font=f)
    draw.text(((W - w) / 2, y), text, font=f, fill=fill)


def card(title, subtitle="", footer=""):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 8], fill=ACCENT)
    centered(d, 400, title, F_TITLE, WHITE)
    if subtitle:
        centered(d, 520, subtitle, F_SUB, MUTED)
    if footer:
        centered(d, H - 110, footer, F_SMALL, MUTED)
    return img


def slide(name, caption, sub="", box=None, label=""):
    """A screenshot (1400x763) scaled onto the canvas with a caption bar; box = highlight in screenshot px."""
    img = Image.new("RGB", (W, H), BG)
    shot = Image.open(D / f"{name}.jpg").convert("RGB")
    cap_h = 150
    scale = min((W - 80) / shot.width, (H - cap_h - 40) / shot.height)
    sw, sh = int(shot.width * scale), int(shot.height * scale)
    x0, y0 = (W - sw) // 2, 20 + (H - cap_h - 40 - sh) // 2
    img.paste(shot.resize((sw, sh), Image.LANCZOS), (x0, y0))
    d = ImageDraw.Draw(img)
    if box:
        bx0, by0, bx1, by1 = box
        d.rounded_rectangle([x0 + bx0 * scale, y0 + by0 * scale, x0 + bx1 * scale, y0 + by1 * scale],
                            radius=10, outline=ACCENT, width=6)
    d.rectangle([0, H - cap_h, W, H], fill=BAR)
    d.rectangle([0, H - cap_h, 10, H], fill=ACCENT)
    if label:
        d.text((50, H - cap_h + 16), label.upper(), font=F_SMALL, fill=ACCENT)
    d.text((50, H - cap_h + 52 if label else H - cap_h + 34), caption, font=F_CAP, fill=WHITE)
    if sub:
        d.text((50, H - cap_h + 100), sub, font=F_CAP2, fill=MUTED)
    return img


# -- terminal replay ---------------------------------------------------------------

COLORS = {"30": (100, 116, 139), "31": (248, 113, 113), "32": (74, 222, 128), "33": (250, 204, 21),
          "34": (96, 165, 250), "35": (232, 121, 249), "36": (34, 211, 238), "37": WHITE}
COLS, ROWS = 110, 27
CSI = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])")


class Term:
    def __init__(self):
        self.lines = [[]]
        self.r = self.c = 0
        self.style = (WHITE, False)

    def _line(self):
        while len(self.lines) <= self.r:
            self.lines.append([])
        ln = self.lines[self.r]
        while len(ln) < self.c:
            ln.append((" ", self.style))
        return ln

    def feed(self, s):
        s = s.replace("/Users/nschwermann", "~")
        i = 0
        while i < len(s):
            m = CSI.match(s, i)
            if m:
                args, cmd = m.group(1), m.group(2)
                n = int(args) if args.isdigit() else 1
                if cmd == "A":
                    # Docker redraws whole lines after moving up; clear them so no stale tail is left.
                    self.r = max(0, self.r - n)
                    self.redraw = True
                    self._line().clear()
                elif cmd == "B":
                    self.r += n
                elif cmd == "G":
                    self.c = max(0, (int(args) if args.isdigit() else 1) - 1)
                elif cmd == "K":
                    del self._line()[self.c:]
                elif cmd == "m":
                    fg, bold = self.style
                    for p in (args or "0").split(";"):
                        if p in ("0", ""):
                            fg, bold = WHITE, False
                        elif p == "1":
                            bold = True
                        elif p in COLORS:
                            fg = COLORS[p]
                    self.style = (fg, bold)
                i = m.end()
                continue
            ch = s[i]
            i += 1
            if ch == "\r":
                self.c = 0
            elif ch == "\n":
                self.r += 1
                existing = self.r < len(self.lines)
                ln = self._line()
                if existing and getattr(self, "redraw", False):
                    ln.clear()
                elif not existing:
                    self.redraw = False
            elif ch == "\x1b":
                continue
            elif ch >= " ":
                if self.c >= COLS:
                    self.r += 1
                    self.c = 0
                ln = self._line()
                if self.c < len(ln):
                    ln[self.c] = (ch, self.style)
                else:
                    ln.append((ch, self.style))
                self.c += 1
                # Docker's redraws can leave a longer stale tail; trimmed when a line is rewritten from col 0.

    def render(self, caption):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        x0, y0, x1, y1 = 40, 30, W - 40, H - 170
        d.rounded_rectangle([x0, y0, x1, y1], radius=14, fill=(2, 6, 23), outline=(51, 65, 85), width=2)
        d.rounded_rectangle([x0, y0, x1, y0 + 46], radius=14, fill=(30, 41, 59))
        d.rectangle([x0, y0 + 30, x1, y0 + 46], fill=(30, 41, 59))
        for k, col in enumerate([(248, 113, 113), (250, 204, 21), (74, 222, 128)]):
            d.ellipse([x0 + 22 + k * 30, y0 + 15, x0 + 38 + k * 30, y0 + 31], fill=col)
        centered(d, y0 + 9, "erpnext-agent-tools: demo/migrate-demo.sh", F_SMALL, MUTED)
        last_row = max(self.r, max((k for k, ln in enumerate(self.lines) if ln), default=0))
        top = max(0, last_row - ROWS + 1)
        cw, lh = d.textlength("M", font=F_MONO), 30
        for k in range(top, min(len(self.lines), top + ROWS)):
            y = y0 + 64 + (k - top) * lh
            for j, (ch, (fg, bold)) in enumerate(self.lines[k][:COLS]):
                if ch != " ":
                    d.text((x0 + 28 + j * cw, y), ch, font=F_MONO, fill=fg, stroke_width=1 if bold else 0, stroke_fill=fg)
        d.rectangle([0, H - 150, W, H], fill=BAR)
        d.rectangle([0, H - 150, 10, H], fill=ACCENT)
        d.text((50, H - 134), "2 · THE MIGRATION", font=F_SMALL, fill=ACCENT)
        d.text((50, H - 98), caption, font=F_CAP, fill=WHITE)
        return img


def replay(cast_path, cap_gap=0.7, hold=3.0):
    events = json.load(open(cast_path))
    term = Term()
    timeline, t, prev = [], 0.0, 0.0
    for et, chunk in events:
        t += min(et - prev, cap_gap)
        prev = et
        timeline.append((t, chunk))
    captions = [("== 0.", "Start from an empty ERPNext site"), ("== 1.", "Snapshot QuickBooks: read-only, every record, monthly trial balances"),
                ("== 2.", "Plan: a reviewable dry run, nothing written yet"), ("== 3.", "Apply: 512 documents in about 25 seconds"),
                ("== 4.", "Verify against QuickBooks' own trial balances, every month-end"), ("== 5.", "Run it again: nothing is created twice")]
    caption, idx, n = captions[0][1], 0, int((t + hold) * FPS)
    seen = ""
    first = True
    for f in range(n):
        now = f / FPS
        while idx < len(timeline) and timeline[idx][0] <= now:
            term.feed(timeline[idx][1])
            seen += timeline[idx][1]
            idx += 1
            for marker, cap in captions:
                if marker in timeline[idx - 1][1]:
                    caption = cap
        img = term.render(caption)
        if first:
            fade_to(img)
            first = False
        ff.stdin.write(img.tobytes())
        global frame_count
        frame_count += 1
    globals()["last"] = img


# -- the video ---------------------------------------------------------------------

emit(card("QuickBooks Online  →  ERPNext", "Full-history migration, verified to the cent", "erpnext-agent-tools · Anumatech"), 4)

for name, cap, sub, box in [
    ("qbo1", "A QuickBooks Online company (Intuit sandbox)", "Intuit's sample data plus two years of seeded history: Jan 2024 to Nov 2026", None),
    ("qbo2", "Its chart of accounts, with sub-accounts", "90 accounts: banks, cards, A/R, A/P, income, expenses, equity", None),
    ("qbo3", "Invoices, payments, bills, expenses, deposits, transfers, journal entries", "About 300 transactions across three fiscal years", None),
    ("qbo4", "QuickBooks' trial balance as of Nov 24, 2026", "", None),
    ("qbo5", "Total: $51,090.83", "This is the number ERPNext has to match, account by account", (366, 694, 1086, 720)),
]:
    img = slide(name, cap, sub, box, label="1 · The QuickBooks company")
    fade_to(img)
    emit(img, 4.5 if box else 3.8)

replay(HERE / "migration.cast.json")

for name, cap, sub, box in [
    ("erp1", "ERPNext's own Trial Balance report, fiscal year 2026", "Same accounts, same balances", None),
    ("erp2", "Total: $51,090.83, the same to the cent", "Verified at all 35 month-ends, plus every customer and vendor balance", (296, 632, 1366, 664)),
    ("erp3", "QuickBooks' account structure carried over", "Parents that held their own postings get an \"(Other)\" account; duplicate names get their path", None),
    ("erp4", "Every record keeps its QuickBooks reference", "Invoices, payments, journal entries: traceable back to the source, and safe to re-run", (296, 110, 690, 215)),
    ("erp5", "Each finished year closed into Retained Earnings", "The way QuickBooks does it implicitly", None),
]:
    img = slide(name, cap, sub, box, label="3 · ERPNext matches")
    fade_to(img)
    emit(img, 4.8 if box else 3.8)

end = card("35 month-ends · 3 fiscal years · 0.00 difference",
           "Next: agent tools on ERPNext, read-only by default, writes by approval, fully audited",
           "erpnext-agent-tools · Anumatech")
fade_to(end)
emit(end, 5)

ff.stdin.close()
ff.wait()
print(f"{frame_count} frames, {frame_count / FPS:.1f}s -> {OUT}")
