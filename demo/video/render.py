"""Render one of the four narrated demo videos, and a poster image next to it:
  migration: title, QBO screenshots, the replayed terminal, ERPNext screenshots;
  agent: the replayed agent demo, then ERPNext screenshots of the review;
  eval: slides drawn from eval/v2/report.md, and the replayed v2 run;
  cost: the replayed benchmark run, and slides drawn from bench/results/report.md;
  full: the one video for the README and YouTube, seven chapters from demo/video/script.md, reusing the scenes above.

Frames are drawn with Pillow and piped to ffmpeg as raw RGB, so nothing piles up on disk.
Usage (from the repo root):
  uv run --no-project --with pillow python demo/video/render.py <migration|agent|eval|cost|full> docs/media/<name>-demo.mp4
The eval video takes an optional third argument, the report.md to draw its slides from.

Inputs, next to this file: shots/*.jpg (1400x763 browser screenshots), the terminal recordings made with record.py
(migration.cast.json: `python demo/video/record.py demo/video/migration.cast.json env NO_PAUSE=1 demo/migrate-demo.sh`;
agent.cast.json: see agent-site.sh, which sets up the separate site it's recorded against; the eval and cost
recordings live with their reports, in eval/v2/footage/ and bench/footage/) and narration.json
(the voice-over, one line per scene id).
Each line is spoken by ElevenLabs once and cached in voice/ under a hash of its text and voice settings;
a missing clip needs ELEVENLABS_API_KEY. A scene lasts as long as its line needs, and in the terminal
replay each step's line is keyed to text in the cast, and the replay holds until the line has been said.
Add scenes by adding screenshots, slide() calls below and their lines in narration.json.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import urllib.request
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1920, 1080, 30
HERE = Path(__file__).resolve().parent
D = HERE / "shots"
VIDEOS = ("migration", "agent", "eval", "cost", "full")
if len(sys.argv) not in (3, 4) or sys.argv[1] not in VIDEOS:
    sys.exit(f"usage: render.py {{{'|'.join(VIDEOS)}}} <out.mp4> [eval report.md, default eval/v2/report.md]")
WHICH, OUT = sys.argv[1], sys.argv[2]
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

# -- narration ---------------------------------------------------------------------

SR, PAD = 48000, 0.4  # PAD: silence after a line before the scene moves on
VOICE_DIR = HERE / "voice"


def clip(name, text, voice):
    """The cached mp3 for one line, generated with ElevenLabs if its text or voice changed."""
    key = hashlib.sha256(json.dumps([text, voice], sort_keys=True).encode()).hexdigest()[:10]
    path = VOICE_DIR / f"{name}-{key}.mp3"
    if not path.exists():
        api_key = os.environ.get("ELEVENLABS_API_KEY") or sys.exit(f"narration '{name}' changed: set ELEVENLABS_API_KEY")
        body = {"text": text, "model_id": voice["model_id"], "voice_settings": voice["voice_settings"]}
        req = urllib.request.Request(f"https://api.elevenlabs.io/v1/text-to-speech/{voice['voice_id']}"
                                     "?output_format=mp3_44100_128", json.dumps(body).encode(),
                                     {"xi-api-key": api_key, "Content-Type": "application/json"})
        audio = urllib.request.urlopen(req, timeout=120).read()
        VOICE_DIR.mkdir(exist_ok=True)
        for old in VOICE_DIR.glob(f"{name}-*.mp3"):
            if re.fullmatch(rf"{re.escape(name)}-[0-9a-f]{{10}}", old.stem):
                old.unlink()
        path.write_bytes(audio)
        print(f"voiced {name}: {len(text)} chars")
    return path


def pcm(path):
    """Mono 16-bit PCM, with leading and trailing silence trimmed so timing is exact."""
    trim = "silenceremove=start_periods=1:start_threshold=-50dB"
    return subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-af", f"{trim},areverse,{trim},areverse",
                           "-f", "s16le", "-ac", "1", "-ar", str(SR), "-"], capture_output=True, check=True).stdout


NARRATION = json.load(open(HERE / "narration.json"))
LINES = {name: pcm(clip(name, text, NARRATION["voice"])) for name, text in NARRATION["lines"].items()}
# A line voiced in parts plays them back to back, a sentence pause apart, as one line: a lead-in can be
# added in front of a take without voicing the take again.
for name, parts in NARRATION.get("joined", {}).items():
    LINES[name] = (b"\0\0" * int(SR * 0.3)).join(LINES[part] for part in parts)
cues: list[tuple[float, str]] = []  # (start second, line name)


def say(name, delay=0.0):
    """Start a line `delay` seconds from the current frame; returns when it ends, relative to now."""
    if name not in LINES:
        return 0.0
    cues.append((frame_count / FPS + delay, name))
    return delay + len(LINES[name]) / 2 / SR


TMP = Path(tempfile.mkdtemp())
ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                       "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
                       "-preset", "medium", str(TMP / "video.mp4")], stdin=subprocess.PIPE)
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
    caption_bar(d, caption, sub, label)
    return img


def caption_bar(d, caption, sub="", label="", cap_h=150):
    d.rectangle([0, H - cap_h, W, H], fill=BAR)
    d.rectangle([0, H - cap_h, 10, H], fill=ACCENT)
    if label:
        d.text((50, H - cap_h + 16), label.upper(), font=F_SMALL, fill=ACCENT)
    d.text((50, H - cap_h + 52 if label else H - cap_h + 34), caption, font=F_CAP, fill=WHITE)
    if sub:
        d.text((50, H - cap_h + 100), sub, font=F_CAP2, fill=MUTED)


# -- terminal replay ---------------------------------------------------------------

COLORS = {"30": (100, 116, 139), "31": (248, 113, 113), "32": (74, 222, 128), "33": (250, 204, 21),
          "34": (96, 165, 250), "35": (232, 121, 249), "36": (34, 211, 238), "37": WHITE}
COLS, ROWS = 110, 27
CSI = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])")


class Term:
    def __init__(self, title, label):
        self.title, self.label = title, label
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
                if cmd in "AF":
                    # Docker and live tables redraw whole lines after moving up; clear them so no stale tail is left.
                    self.r = max(0, self.r - n)
                    if cmd == "F":
                        self.c = 0
                    self.redraw = True
                    self._line().clear()
                elif cmd == "B":
                    self.r += n
                elif cmd == "G":
                    self.c = max(0, (int(args) if args.isdigit() else 1) - 1)
                elif cmd == "K":
                    del self._line()[0 if args == "2" else self.c:]
                elif cmd == "m":
                    fg, bold = self.style
                    for p in (args or "0").split(";"):
                        if p in ("0", ""):
                            fg, bold = WHITE, False
                        elif p == "1":
                            bold = True
                        elif p == "2":
                            fg = MUTED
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
            elif ch == "\t":
                self.c = (self.c // 8 + 1) * 8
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
        centered(d, y0 + 9, self.title, F_SMALL, MUTED)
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
        d.text((50, H - 134), self.label.upper(), font=F_SMALL, fill=ACCENT)
        d.text((50, H - 98), caption, font=F_CAP, fill=WHITE)
        return img


def replay(cast_path, title, label, captions, lines, start=None, split_lines=False, poster=(), cap_gap=0.4, hold=1.5, stop=None):
    """Replay the cast with idle gaps capped. A chunk holding a step marker or a cue's text waits until the
    line before it has been said, so the voice never runs ahead of (or behind) the step on screen.
    captions: (marker, caption) pairs; lines: (text, line name) pairs, each line starting when the first chunk
    containing its text is shown; a name with no line in narration.json only holds the replay until the line
    before it ends. start: skip the cast up to the first chunk containing this text. split_lines: feed each
    output line as its own chunk, so a long burst of output can be held partway through. poster: line names
    whose screen goes into the poster. stop: end the replay before the first chunk containing this text."""
    global frame_count
    events = json.load(open(cast_path))
    if start:
        events = events[next(k for k, (_, chunk) in enumerate(events) if start in chunk):]
    if split_lines:
        # One chunk per line; long plain lines (the agent's answer) wrap at word boundaries, as a reader's terminal would.
        # A line split across two chunks is joined first, and shown when its last part arrives.
        split, buf = [], ""
        for et, chunk in events:
            *done, buf = (buf + chunk).split("\n")
            split += [(et, line + "\n") for line in done]
        events = [(et, part) for et, line in split + ([(events[-1][0], buf)] if buf else [])
                  for part in (["\r\n".join(textwrap.wrap(line.rstrip("\r\n"), COLS - 1)) + "\r\n"]
                               if len(line) > COLS and "\x1b" not in line else [line])]
    if stop:
        events = events[:next(k for k, (_, chunk) in enumerate(events) if stop in chunk)]
    term = Term(title, label)
    timeline, t, prev = [], 0.0, events[0][0] if start else 0.0
    for et, chunk in events:
        t += min(et - prev, cap_gap)
        prev = et
        timeline.append((t, chunk))
    lines = list(lines)
    caption, idx, clock, busy = captions[0][1], 0, 0.0, 0.0
    fade_to(term.render(caption))
    while True:
        now = frame_count / FPS
        while idx < len(timeline) and timeline[idx][0] <= clock:
            chunk = timeline[idx][1]
            line = next(((text, name) for text, name in lines if text in chunk), None)
            if (line or any(m in chunk for m, _ in captions)) and now < busy:
                break
            if line:
                lines.remove(line)
                busy = now + say(line[1]) + PAD
            term.feed(chunk)
            idx += 1
            caption = next((cap for m, cap in captions if m in chunk), caption)
            if line and line[1] in poster:
                POSTER.append(term.render(caption))
        held = idx < len(timeline) and timeline[idx][0] <= clock
        if idx == len(timeline) and clock >= t + hold and now >= busy:
            break
        img = term.render(caption)
        ff.stdin.write(img.tobytes())
        frame_count += 1
        if not held:
            clock += 1 / FPS
    globals()["last"] = img


# -- slides drawn from the eval report ----------------------------------------------

REPORT = Path(sys.argv[3]) if len(sys.argv) > 3 else HERE.parent.parent / "eval" / "v2" / "report.md"
F_HEAD = font(SANS, 52)
PANEL, RULE, GOOD, BAD = (2, 6, 23), (51, 65, 85), (74, 222, 128), (248, 113, 113)


def md_table(heading, nth=0, report=None):
    """The nth markdown table after a heading (None: from the top) in a report, as (header, rows), cells stripped
    of ** and `."""
    text = (report or REPORT).read_text(encoding="utf-8-sig").splitlines()
    k = 0 if heading is None else next(i for i, l in enumerate(text) if l.startswith("#") and l.lstrip("#").strip() == heading)
    for _ in range(nth + 1):
        while not text[k].startswith("|"):
            k += 1
        rows = []
        while k < len(text) and text[k].startswith("|"):
            cells = [c.strip().replace("**", "").replace("`", "") for c in text[k].strip().strip("|").split("|")]
            if not set("".join(cells)) <= set("-: "):
                rows.append(cells)
            k += 1
    return rows[0], rows[1:]


def wrap(d, text, f, width):
    out, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if d.textlength(trial, font=f) <= width or not line:
            line = trial
        else:
            out.append(line)
            line = word
    return out + [line] if line else out


def table(title, header, rows, widths, caption, sub="", label="", boxes=(), tint=(), size=25, pad=0.4, right=(), color_col=None):
    """A table on a dark panel. widths: column widths in px; boxes: row indexes to outline; tint: row indexes to
    shade; right: right-aligned column indexes; color_col: a column whose yes/no is drawn green/red."""
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f = font(SANS, size)
    x0, y = (W - sum(widths)) // 2, 40
    d.text((x0, y), title, font=F_HEAD, fill=WHITE)
    y += 90
    lh, pd = int(size * 1.3), int(size * pad)
    wrapped = [[wrap(d, c, f, w - 24) for c, w in zip(cells, widths)] for cells in [header] + rows]
    heights = [max(len(w) for w in r) * lh + 2 * pd for r in wrapped]
    d.rounded_rectangle([x0 - 20, y - 10, x0 + sum(widths) + 20, y + sum(heights) + 10], radius=14,
                        fill=PANEL, outline=RULE, width=2)
    spans = []
    for r, (cells, h) in enumerate(zip(wrapped, heights)):
        if r - 1 in tint:
            d.rectangle([x0 - 8, y + 1, x0 + sum(widths) + 8, y + h - 1], fill=(30, 41, 59))
        x = x0
        for c, (texts, w) in enumerate(zip(cells, widths)):
            for i, t in enumerate(texts):
                fill = MUTED if r == 0 else WHITE
                if r and c == color_col:
                    fill = GOOD if t == "yes" else BAD if t == "no" else fill
                tx = x + w - 12 - d.textlength(t, font=f) if c in right else x + 12
                d.text((tx, y + pd + i * lh), t, font=f, fill=fill)
            x += w
        spans.append((y, y + h))
        y += h
        if r < len(rows):
            d.line([x0, y, x0 + sum(widths), y], fill=RULE, width=1)
    for b in boxes:
        d.rounded_rectangle([x0 - 8, spans[b + 1][0] + 1, x0 + sum(widths) + 8, spans[b + 1][1] - 1],
                            radius=8, outline=ACCENT, width=4)
    caption_bar(d, caption, sub, label)
    return img


def bullets(title, items, caption, sub="", label=""):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    x0, y = 140, 70
    d.text((x0, y), title, font=F_HEAD, fill=WHITE)
    y += 130
    for item in items:
        texts = wrap(d, item, F_CAP, W - 2 * x0 - 60)
        d.ellipse([x0, y + 16, x0 + 14, y + 30], fill=ACCENT)
        for i, t in enumerate(texts):
            d.text((x0 + 44, y + i * 54), t, font=F_CAP, fill=WHITE)
        y += len(texts) * 54 + 40
    caption_bar(d, caption, sub, label)
    return img


# -- the videos --------------------------------------------------------------------

POSTER: list[Image.Image] = []  # the first two become <out>-poster.jpg, side by side
FOOT = "erpnext-agent-tools · Anumatech"


def show(img, line, least=3.2, poster=False):
    fade_to(img)
    if poster:
        POSTER.append(img)
    emit(img, max(least, say(line) + PAD))


def migration(chapter=None):
    """chapter: in the full video, one label for every scene, and the chapter card says the title line instead."""
    lab = (lambda default: chapter) if chapter else (lambda default: default)
    if not chapter:
        emit(card("QuickBooks Online  →  ERPNext", "Full-history migration, verified to the cent", FOOT),
             max(4, say("title", 0.6) + PAD))
    for name, cap, sub, box in [
        ("qbo1", "A QuickBooks Online company (Intuit sandbox)", "Intuit's sample data plus two years of seeded history: Jan 2024 to Nov 2026", None),
        ("qbo2", "Its chart of accounts, with sub-accounts", "90 accounts: banks, cards, A/R, A/P, income, expenses, equity", None),
        ("qbo3", "Invoices, payments, bills, expenses, deposits, transfers, journal entries", "About 300 transactions across three fiscal years", None),
        ("qbo4", "QuickBooks' trial balance as of Nov 24, 2026", "", None),
        ("qbo5", "Total: $51,090.83", "This is the number ERPNext has to match, account by account", (366, 694, 1086, 720)),
    ]:
        show(slide(name, cap, sub, box, label=lab("1 · The QuickBooks company")), name, 4.5 if box else 3.8, poster=name == "qbo5")
    replay(HERE / "migration.cast.json", "erpnext-agent-tools: demo/migrate-demo.sh", lab("2 · The migration"),
           [("== 0.", "Start from an empty ERPNext site"), ("== 1.", "Snapshot QuickBooks: read-only, every record, monthly trial balances"),
            ("== 2.", "Plan: a reviewable dry run, nothing written yet"), ("== 3.", "Apply: 512 documents in about 25 seconds"),
            ("== 4.", "Verify against QuickBooks' own trial balances, every month-end"), ("== 5.", "Run it again: nothing is created twice")],
           # Steps 2, 4 and 5 speak once their output is up.
           [("== 0.", "step0"), ("== 1.", "step1"), ("512 operations", "step2"), ("== 3.", "step3"),
            ("'done': 512", "step3-done"), ("month-ends at 0.00", "step4"), ("'done': 0,", "step5")])
    for name, cap, sub, box in [
        ("erp1", "ERPNext's own Trial Balance report, fiscal year 2026", "Same accounts, same balances", None),
        ("erp2", "Total: $51,090.83, the same to the cent", "Verified at all 35 month-ends, plus every customer and vendor balance", (296, 632, 1366, 664)),
        ("erp3", "QuickBooks' account structure carried over", "Parents that held their own postings get an \"(Other)\" account; duplicate names get their path", None),
        ("erp4", "Every record keeps its QuickBooks reference", "Invoices, payments, journal entries: traceable back to the source, and safe to re-run", (296, 110, 690, 215)),
        ("erp5", "Each finished year closed into Retained Earnings", "The way QuickBooks does it implicitly", None),
    ]:
        show(slide(name, cap, sub, box, label=lab("3 · ERPNext matches")), name, 4.8 if box else 3.8, poster=name == "erp2")
    img = card("35 month-ends · 3 fiscal years · 0.00 difference", "Verified against QuickBooks' own trial balances", FOOT)
    fade_to(img)
    emit(img, max(4, say("end") + 1.5))


# Desk screenshots of the agent demo site, after the run: (shot, caption, sub, highlight box in screenshot px).
AGENT_SHOTS = [
    ("agent1", "The review list: date, amount, decision, confidence", "The score is computed by the server from the evidence, never by the agent", (400, 148, 1120, 708)),
    ("agent2", "Approve or Reject on every row", "", (1182, 180, 1332, 708)),
    ("agent3", "Approved: the proposal is applied", "Posted by the person who approved it, through ERPNext's bank reconciliation", (240, 180, 1356, 216)),
    ("agent4", "The bank line is reconciled", "Against the journal entry the approval created", (311, 416, 1081, 492)),
    ("agent5", "The Agent Action Log", "Every call the agent made, allowed or denied, logged inside ERPNext", (241, 136, 1358, 172)),
]


def agent():
    emit(card("An agent works the bank queue", "ERPNext · read-only by default · writes only by approval · every call audited", FOOT),
         max(4, say("agent", 0.6) + PAD))
    # The agent demo (demo/agent-demo.sh), recorded against its own site; step 1 (creating the agent user) is skipped.
    replay(HERE / "agent.cast.json", "erpnext-agent-tools: demo/agent-demo.sh", "1 · An agent works the bank queue",
           [("== 2.", "Two bank statements: 13 checking lines, 3 on the Mastercard"),
            ("== 3.", "The rules engine first: no model, every proposal scored by the server"),
            ("== 4.", "Claude, through the MCP server, works only what the rules left"),
            ("== 5.", "The agent's key can't write to the ledger: it can only file proposals")],
           [("== 2.", "imp"), ("== 3.", "rules"), ("Filed 14", "rules2"), ("== 4.", "claude"),
            ("I filed no new proposals", "claude2"), ("## Proposals from the rules engine", "claude3"),
            ("**AP-00001**", "hold"), ("HTTP 403", "deny")],
           start="== 2.", split_lines=True, poster=("rules2",))
    for name, cap, sub, box in AGENT_SHOTS:
        show(slide(name, cap, sub, box, label="2 · A person decides, in ERPNext"), name, poster=name == "agent1")
    end = card("Rules first, AI for the rest", "A person approves every write. Every call is logged.", FOOT)
    fade_to(end)
    emit(end, max(4, say("close") + 1.5))


def columns(head, rows, names):
    """Keep only the named columns of a table."""
    keep = [head.index(n) for n in names]
    return [head[k] for k in keep], [[r[k] for k in keep] for r in rows]


def evaluation():
    """The judgment eval, v2. Tables are read from the report at render time, so every number on screen is the report's."""
    emit(card("Which model makes the judgment calls?", "Judgment eval v2 · 1,196 cases · pre-registered · 95% intervals", FOOT),
         max(4, say("e-title", 0.6) + PAD))
    head, rows = md_table("How to read this report")
    show(table("Four questions code can't settle alone", head, rows, [330, 700, 760],
               "The rules engine decides most bank lines with no model", "What's left is these four judgments",
               label="1 · Why", size=30), "e-why")
    head, rows = md_table(None)
    show(table("The cases, split before any model ran", head, rows, [400, 260, 330, 360, 400],
               "Written by an AI agent, each with its label; a person's review is pending",
               "Dev (about 30%) only chooses thresholds; every number reported is from test (about 70%)",
               "2 · The cases and the run", size=34, right={1, 2, 3, 4}), "e-cases")
    replay(REPORT.parent / "footage" / "full-run.cast.json", "erpnext-agent-tools: eval/run.py --live", "2 · The cases and the run",
           [("Judgment eval v2:", "The full run, sped up: 4 models, every case 3 times"),
            ("Done.", "Every call logged; the cost is from each call's own token counts")],
           [("Judgment eval v2:", "e-run"), ("Done.", "e-spent")],
           start="Judgment eval v2:", cap_gap=0.03, hold=1.0)
    head, rows = md_table("What changed from v1, and did the conclusions hold?", nth=1)
    head, rows = columns(head, rows, ["Judgment", "Model", "v1 accuracy", "v2 accuracy"])
    perfect = [i for i, r in enumerate(rows) if r[2].startswith("100.0%")]
    show(table("v1's 100% scores, with 95% intervals", head, rows, [380, 280, 420, 420],
               "About 50 cases a judgment: v1's 100% scores reach down to 92% or 93%",
               "Too imprecise to separate 93% from 100%. v2's test sets are 145 to 253 cases",
               "3 · What v2 adds", boxes=perfect, size=23, pad=0.22, right={2, 3}), "e-ci", poster=True)
    head, rows = md_table("Headline (test set)")
    head, rows = columns(head, rows, ["Judgment", "Model", "Accuracy", "Precision", "Cons.", "Meets", "Confident"])
    show(table("The scorecard, on the test set", head, rows, [300, 260, 300, 300, 300, 120, 160],
               "The bar is v1's: accuracy, precision, consistency ≥ 95% (account choice: top-1 ≥ 90%)",
               "Confident: the low end of every interval clears the bar too. Labels as the AI case author set them",
               "3 · What v2 adds", size=22, pad=0.22, right={2, 3, 4}, color_col=5), "e-bar")
    show(bullets("The verdict", [
        "same_payee: Sonnet 5.5, 99.7% [97.7, 100.0]. Clears the bar with confidence.",
        "The account choice: Sonnet 5.5, 99.5% [96.6, 99.9]. Clears the bar with confidence.",
        "is_transfer: Sonnet 5.5, 100.0% [97.7, 100.0]. Meets the bar.",
        "voucher_match: no model for now. Look-alike matches go to a person while the labels await review.",
    ], "Sonnet for three judgments; voucher_match waits on the label review",
        "Test set, 95% intervals in brackets, labels as the AI case author set them", "4 · The verdict"),
        "e-verdict", poster=True)
    show(bullets("Ruled out", [
        "Jev, for all four: it meets the bar on none. Its precision on yes is 80.7% to 89.1%.",
        "Opus 5.5: never significantly more accurate than Sonnet, at about 2.1 times the cost.",
        "Haiku first, escalating to Sonnet when unsure: below Sonnet alone on every judgment, to save about $2.05 a year.",
    ], "Speed and price don't buy back precision", "", "4 · The verdict"), "e-ruled")
    show(bullets("What it costs", [
        "same_payee $0.76, the account choice $0.48, is_transfer $1.01: about $2.25 a year at list price.",
        "voucher_match costs a person's review time instead of model calls.",
        "The whole v2 run: $12.80 at list price (Jev $0.12, Haiku $0.21, Sonnet $3.96, Opus $8.51).",
    ], "720 calls a year per judgment: 3,600 bank lines, 20% needing a model", "", "4 · The verdict"), "e-cost")
    end = card("Still provisional", "is_transfer needs about 75 real transfer cases to clear with confidence · every label awaits review", FOOT)
    fade_to(end)
    emit(end, max(4, say("e-caveat") + 1.5))


BENCH = HERE.parent.parent / "bench"
BENCH_REPORT = BENCH / "results" / "report.md"


def cost():
    """What the agent costs to run. Numbers on slides are read from bench/results/report.md at render time."""
    emit(card("What the agent costs to run", "Haiku, Sonnet and Opus working a month of bank statements", FOOT),
         max(4, say("c-title", 0.6) + PAD))
    replay(BENCH / "footage" / "trial-sonnet-300.cast.json", "erpnext-agent-tools: one benchmark run", "1 · One month, end to end",
           [("== 1.", "Every run starts from the same database and works one month of statements"),
            ("== 4.", "The rules engine first: no model"),
            ("== 5.", "The agent works only what the rules left"),
            ("== 6.", "Scored against the answer every line was generated with")],
           [("== 1.", "c-run"), ("Filed 253 proposals", "c-rules"), ("== 5.", "c-agent"), ("== 6.", "c-score"),
            ("Cost of this month", "scorecard")],  # no line: it marks the poster frame
           split_lines=True, poster=("scorecard",), cap_gap=0.2)
    head, rows = md_table("The short version", report=BENCH_REPORT)
    show(table("What the AI costs, per month", head, rows, [300, 360, 380, 380, 380],
               "Baseline, before the fixes. At 300 lines: Haiku about $0.02 a month, Sonnet $0.19, Opus $0.83",
               "Mean over runs, cheapest and dearest run in brackets; list prices. After the fixes, Sonnet is $0.27 (below)",
               "2 · The bill", size=34), "c-cost")
    show(bullets("What drives the cost", [
        "Output tokens, 35% to 53%: thinking, each proposal's rationale, the final summary.",
        "Cache writes, 34% to 56%: every tool result is written once. The largest are list_proposals, list_accounts "
        "and run_rules' list of what it left.",
        "Cache reads, 7% to 19%. The instructions resent each turn are not a cost driver.",
    ], "Output, and the first read of large tool results", "", "2 · The bill"), "c-drivers")
    show(bullets("Opus at low effort", [
        "$0.83 a month, then $0.33: 61% less, at 300 lines.",
        "31 of 31 proposals right and 51 of 51 declines, against 72 of 84 right at the default effort.",
    ], "Same model, less thinking: cheaper, and no wrong proposals in these runs", "", "2 · The bill"), "c-effort")
    show(bullets("Found by the benchmark: impossible matches", [
        "At its default effort, Opus 5.5 matched customer deposits to unpaid invoices. ERPNext could only refuse "
        "them at approval.",
        "Fixed: the match check now asks the ledger, the way ERPNext does on approval. Opus's 8 such matches are "
        "refused when filed: \"Sales Invoice X doesn't post to Checking, so it can't be matched to this bank line. "
        "To record a customer payment against it, use propose_payment.\"",
        "propose_payment records the payment against the open invoice, reconciled when a person approves it.",
    ], "Refused when filed, with the right move instead", "", "3 · Found and fixed"), "c-match")
    head, rows = md_table("The bank queue: no line is missed", report=BENCH_REPORT)
    show(table("Found by the benchmark: the 500-line cap", head, rows, [330, 150, 290, 230, 170, 210, 200],
               "Every bank line now has a stored state: no line missed at 50,000 or 200,000 lines",
               "Before: run_rules read at most 500 lines, so at 1,000 a month the agent saw only half its queue",
               "3 · Found and fixed", size=26, right={1, 3, 4, 5}), "c-queue")
    head, rows = md_table("The agent with the review tools (Sonnet 5.5, 300 lines)", report=BENCH_REPORT)
    head[0] = "Sonnet 5.5, 300 lines"
    show(table("The review step, fixed", head, rows, [360, 100, 330, 300, 260, 290],
               "It now reviews the engine's uncertain proposals: 6 of 6 traps flagged, against 0 of 12",
               "$0.27 a month instead of $0.19: $0.08 more, about $0.90 a year. All 3 wrong proposals were held",
               "3 · Found and fixed", size=26), "c-review", poster=True)
    end = card("A few dollars a year with Sonnet", "The cost doesn't decide which model to use; accuracy does", FOOT)
    fade_to(end)
    emit(end, max(4, say("c-close") + 1.5))


# -- the full video: seven chapters, narrated from demo/video/script.md ----------------

CHAPTERS: list[tuple[float, str]] = []  # (start second, title): written next to the video for YouTube
EVAL_REPORT = HERE.parent.parent / "eval" / "v2" / "report.md"


def chapter(n, title, subtitle, line=None):
    """A chapter's title card. It says the chapter's first line when given one, else holds briefly in silence."""
    CHAPTERS.append((frame_count / FPS, title))
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 8], fill=ACCENT)
    centered(d, 330, f"CHAPTER {n}", F_SMALL, ACCENT)
    centered(d, 400, title, F_TITLE, WHITE)
    centered(d, 520, subtitle, F_SUB, MUTED)
    centered(d, H - 110, FOOT, F_SMALL, MUTED)
    fade_to(img)
    emit(img, max(2.4, say(line, 0.3) + PAD) if line else 2.4)


def verdict_lines():
    """The Verdict's three Sonnet picks, as the report states them: (judgment, accuracy with its interval)."""
    text = EVAL_REPORT.read_text(encoding="utf-8")
    text = text[text.index("## Verdict"):]
    picks = re.findall(r"^- \*\*(same_payee|The account choice|is_transfer): Sonnet 5\.5\.\*\* ([\d.]+% \[[\d., ]+\])", text, re.M)
    assert len(picks) == 3, picks
    vm = re.search(r"\*\*voucher_match: no model.*?scores ([\d.]+%) \[[\d., ]+\], precision ([\d.]+%)", text)
    jev = re.search(r"same_payee ([\d.]+)%, is_transfer ([\d.]+)%, voucher_match ([\d.]+)%", text)
    assert vm and jev
    return picks, vm.groups(), sorted(float(x) for x in jev.groups())


def full():
    global POSTER
    lab = lambda n, t: f"{n} · {t}"
    # 1. The problem
    CHAPTERS.append((0.0, "The problem"))
    emit(card("QuickBooks Online  →  ERPNext", "With an AI agent that can't write to the books on its own", FOOT),
         max(4, say("f-intro1", 0.6) + PAD))
    show(bullets("This project does two things", [
        "Moves a QuickBooks company to ERPNext with its full history, proven to the cent.",
        "Lets an AI agent work the books, without ever being able to write to them on its own.",
    ], "erpnext-agent-tools", "Open source, on ERPNext v16", lab(1, "The problem")), "f-intro2")

    # 2. The migration (the migration video's scenes and lines, unchanged)
    chapter(2, "The migration", "Full history, verified to the cent", "title")
    migration(chapter=lab(2, "The migration"))
    POSTER = POSTER[1:2]  # keep the ERPNext total; the review list joins it below

    # 3. Rules first, AI for the rest (the agent demo, up to the 403)
    chapter(3, "Rules first, AI for the rest", "The rules engine files most lines; Claude works the rest", "agent")
    replay(HERE / "agent.cast.json", "erpnext-agent-tools: demo/agent-demo.sh", lab(3, "Rules first, AI for the rest"),
           [("== 2.", "Two bank statements: 13 checking lines, 3 on the Mastercard"),
            ("== 3.", "The rules engine first: no model, every proposal scored by the server"),
            ("== 4.", "Claude, through the MCP server, works only what the rules left")],
           [("== 2.", "imp"), ("== 3.", "rules"), ("Filed 14", "rules2"), ("== 4.", "claude"),
            ("I filed no new proposals", "claude2"), ("## Proposals from the rules engine", "claude3"),
            ("**AP-00001**", "hold")],
           start="== 2.", split_lines=True, stop="== 5.")

    # 4. The safety model
    chapter(4, "The safety model", "Read-only agent · a person approves · every call audited")
    replay(HERE / "agent.cast.json", "erpnext-agent-tools: demo/agent-demo.sh", lab(4, "The safety model"),
           [("== 5.", "The agent's key can't write to the ledger: it can only file proposals")],
           [("HTTP 403", "deny")], start="== 5.", split_lines=True)
    for name, cap, sub, box in AGENT_SHOTS:
        show(slide(name, cap, sub, box, label=lab(4, "The safety model")), name, poster=name == "agent1")
    show(table("Compared with Frappe's built-in assistant, Flow", ["", "Frappe Flow", "erpnext-agent-tools"], [
        ["Who the agent is", "The person chatting, with all their permissions", "Its own user, read-only; a direct write gets a 403"],
        ["How a write is approved", "The same person confirms it in the chat", "A Proposal no one can edit, approved in Desk by an Agent Approver"],
        ["Where the AI key lives", "In ERPNext, on the server", "With the agent's client; ERPNext holds none"],
    ], [380, 640, 760], "A breached ERP server has no AI key to steal",
        "Flow keeps its key encrypted, but the decryption key sits in the same site's config", lab(4, "The safety model"),
        size=30), "f-flow")

    # 5. Choosing the model
    chapter(5, "Choosing the model", "1,196 cases · a method fixed before any model ran · 95% intervals")
    head, rows = md_table("How to read this report", report=EVAL_REPORT)
    show(table("Four questions the rules can't settle alone", head, rows, [330, 700, 760],
               "The rules engine decides most bank lines with no model", "Which model, if any, should answer these?",
               lab(5, "Choosing the model"), size=30), "f-m1")
    replay(EVAL_REPORT.parent / "footage" / "full-run.cast.json", "erpnext-agent-tools: eval/run.py --live",
           lab(5, "Choosing the model"),
           # The live table redraws its header in every chunk, so a caption keyed to it would hold the replay
           # until the line ends; the line plays over the run instead, and the run is paced to about its length.
           [("\0", "Four models, every case three times (sped up)")],
           [("Judgment eval v2:", "f-m2")], start="Judgment eval v2:", cap_gap=0.02, hold=1.0)
    picks, (vm_acc, vm_prec), jev = verdict_lines()
    names = {"same_payee": "Same payee", "The account choice": "The account choice", "is_transfer": "Transfers"}
    show(bullets("Sonnet 5.5 makes three of the four calls", [f"{names[j]}: {acc}" for j, acc in picks],
                 "Test set, 95% intervals in brackets", "Each meets the bar: accuracy, precision and consistency of 95% or more (account choice: 90%)",
                 lab(5, "Choosing the model")), "f-m3", poster=True)
    show(bullets("Ruled out, and why", [
        f"Jev: its precision on yes, {jev[0]:.1f}% to {jev[-1]:.1f}%, is too low for a veto or a match.",
        "Opus 5.5: never significantly more accurate than Sonnet, at about twice the cost.",
        "Haiku first, escalating to Sonnet: below Sonnet alone on every judgment, to save about $2 a year.",
    ], "Speed and price don't buy back precision", "", lab(5, "Choosing the model")), "f-m4")
    show(bullets("Voucher matches go to a person", [
        f"No model reached 95% precision. The best, Sonnet 5.5, scored {vm_prec}.",
        "A wrong match posts to the books, so look-alike matches go to a person.",
        "The other three judgments: about $2.25 a year at list price.",
    ], "By design: the agent proposes, a person decides the look-alikes", "", lab(5, "Choosing the model")), "f-m5")

    # 6. Scale and cost
    chapter(6, "Scale and cost", "Synthetic months, every line generated with its answer")
    replay(BENCH / "footage" / "trial-sonnet-300.cast.json", "erpnext-agent-tools: one benchmark run", lab(6, "Scale and cost"),
           [("== 1.", "Every run starts from the same database and works one month of statements"),
            ("== 4.", "The rules engine first: no model")],
           [("== 1.", "f-b1")], split_lines=True, cap_gap=0.2, stop="== 5.")
    show(bullets("One month, 300 lines", [
        "The rules engine files 86% to 88% of the lines, with no model.",
        "The agent works the 35 to 40 lines that are left.",
        "Sonnet 5.5: about $0.27 a month, or about $3 a year.",
    ], "Measured after the fixes below; list prices", "", lab(6, "Scale and cost")), "f-b2")
    show(bullets("Found by the benchmark, then fixed", [
        "Matches ERPNext couldn't reconcile: now refused when they're filed.",
        "A 500-line cap on the queue: every bank line now has a stored state.",
        "A review step that caught none of the traps: it now flags all six.",
    ], "Each one fixed, then measured again", "", lab(6, "Scale and cost")), "f-b3")
    show(bullets("Matches ERPNext couldn't reconcile", [
        "The match check now asks the ledger, the way ERPNext does when a match is approved.",
        "Opus 5.5's 8 impossible matches are refused when filed, with a pointer to the right tool.",
        "propose_payment records the payment against the open invoice, reconciled when a person approves it.",
    ], "Refused when filed, with the right move instead", "", lab(6, "Scale and cost")), "f-b4")
    head, rows = md_table("The bank queue: no line is missed", report=BENCH_REPORT)
    show(table("No bank line is missed", head, rows, [330, 150, 290, 230, 170, 210, 200],
               "Every bank line has a stored state: none missed at 50,000 or 200,000 lines",
               "Measured with the rules engine alone, on a scratch site", lab(6, "Scale and cost"),
               size=26, right={1, 3, 4, 5}), "f-b5")
    head, rows = md_table("The agent with the review tools (Sonnet 5.5, 300 lines)", report=BENCH_REPORT)
    head[0] = "Sonnet 5.5, 300 lines"
    head, rows = columns(head, rows, [head[0], "Runs", "Right / wrong proposals", "Word-collision traps flagged"])
    show(table("The agent reviews the rules engine's work", head, rows, [420, 140, 420, 420],
               "6 of 6 planted word-collision traps flagged, where before it caught none",
               "Its concerns only lower a proposal's tier; a person still approves or rejects", lab(6, "Scale and cost"),
               size=30), "f-b6")

    # 7. Close
    chapter(7, "Close", "Your books, in your own ERP")
    show(card("Verified to the cent · approved by a person", "A measurement behind every choice", FOOT), "f-z1", 4)
    end = card("Rules first, AI for the rest", "A person approves every write. Every call is logged.", FOOT)
    fade_to(end)
    emit(end, max(4, say("close") + 1.5))


{"migration": migration, "agent": agent, "eval": evaluation, "cost": cost, "full": full}[WHICH]()

ff.stdin.close()
ff.wait()

# -- audio: lay each line at its cue on one track, normalize to -16 LUFS, mux as AAC ----------

track = bytearray(round(frame_count / FPS * SR) * 2)
end_at = 0
for start, name in sorted(cues):
    at = round(start * SR) * 2
    assert at >= end_at, f"narration '{name}' overlaps the line before it"
    data = LINES[name][:len(track) - at]
    track[at:at + len(data)] = data
    end_at = at + len(data)
with wave.open(str(TMP / "voice.wav"), "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes(bytes(track))
norm = "loudnorm=I=-16:TP=-1.5:LRA=11"
probe = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(TMP / "voice.wav"), "-af", f"{norm}:print_format=json",
                        "-f", "null", "-"], capture_output=True, text=True, check=True).stderr
m = json.loads(probe[probe.rindex("{"):probe.rindex("}") + 1])
norm += (f":measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}"
         f":measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(TMP / "video.mp4"), "-i", str(TMP / "voice.wav"),
                "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", f"{norm},aresample={SR}", "-c:a", "aac",
                "-b:a", "128k", "-ac", "1", "-movflags", "+faststart", OUT], check=True)
shutil.rmtree(TMP)
for start, name in sorted(cues):
    print(f"{start:6.2f}  {len(LINES[name]) / 2 / SR:5.2f}s  {name}")
print(f"{frame_count} frames, {frame_count / FPS:.1f}s -> {OUT}")
if CHAPTERS:
    stamp = lambda t: f"{int(t // 60)}:{int(t % 60):02d}"
    Path(OUT).with_name(Path(OUT).stem + "-chapters.txt").write_text(
        "".join(f"{stamp(t)} {title}\n" for t, title in CHAPTERS))
    print("".join(f"  {stamp(t)} {title}\n" for t, title in CHAPTERS), end="")
if len(POSTER) >= 2:
    poster = Image.new("RGB", (W, H // 2), BG)
    for k, frame in enumerate(POSTER[:2]):
        poster.paste(frame.convert("RGB").resize((W // 2, H // 2), Image.LANCZOS), (k * W // 2, 0))
    poster.save(Path(OUT).with_name(Path(OUT).stem + "-poster.jpg"), quality=88)
