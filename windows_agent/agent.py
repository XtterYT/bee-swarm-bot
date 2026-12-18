"""Beeswarm screen reader (runs on the Windows PC that runs Roblox).

Every 30 minutes (run by Windows Task Scheduler, so nothing stays in memory in between) it grabs ONLY the buff bar (and the Honey/Pollen box) in memory, reads the
numbers with Tesseract OCR, sends them to the dashboard on your Pi, and throws the image
away. Screenshots are never written to disk (except the small "unknown icon" crops you
create on purpose with the `label` command, which are deleted after labelling).

Usage:
  python agent.py preview   draw the capture boxes on a screenshot so you can check them
  python agent.py label     name the buff icons (do this once, repeat when a new buff appears)
  python agent.py once      capture + send one time (for testing)
  python agent.py           run forever (every `interval_min` minutes)
"""
import collections
import json
import os
import re
import sys
import time
import urllib.request

import numpy as np
from PIL import Image, ImageDraw, ImageGrab, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")
ICONS = os.path.join(HERE, "icons.json")
UNKNOWN = os.path.join(HERE, "unknown")

DEFAULTS = {
    "pi_url": "http://192.168.1.50:8080",   # address of your Pi dashboard
    "key": "change-me",                      # must equal AGENT_KEY in the Pi's .env
    "interval_min": 30,
    "buff_region": [0, 28, 560, 40],         # left, top, width, height in screen pixels
    "tile_pitch": 38.0,                      # distance between icons in pixels
    "honey_region": [660, 0, 290, 22],       # the Honey bar at the top of the game
    "pollen_region": [960, 0, 290, 22],      # the Pollen bar
    "match_threshold": 20,        # lower = stricter icon matching
}


def load_config():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG):
        cfg.update(json.load(open(CONFIG)))
    else:
        json.dump(DEFAULTS, open(CONFIG, "w"), indent=2)
        print("Created config.json - edit it (pi_url and key at least), then run again.")
    return cfg


def grab(region):
    x, y, w, h = region
    return ImageGrab.grab(bbox=(x, y, x + w, y + h))


# ---------- reading numbers ----------
_engine = None


def engine():
    global _engine
    if _engine is None:  # loaded only when needed; the whole process exits after each run
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def ocr_texts(img, scales=(3, 4, 5)):
    """Read the image at a few zoom levels (small game text is unreliable at one size)."""
    texts = []
    for scale in scales:
        big = img.convert("RGB").resize((img.width * scale, img.height * scale), Image.BICUBIC)
        big = ImageOps.expand(big, border=20, fill=(0, 0, 0))
        result, _ = engine()(np.array(big), use_cls=False)
        texts.append(" ".join(r[1] for r in result) if result else "")
    return texts


def ocr_text(img, scales=(3, 4, 5)):
    """Best guess text: the digits that most zoom levels agree on (longest wins a tie)."""
    texts = [t for t in ocr_texts(img, scales) if any(c.isdigit() for c in t)]
    if not texts:
        return ""
    key = lambda t: "".join(c for c in t if c.isdigit() or c in ".,/")
    counts = collections.Counter(key(t) for t in texts)
    best = max(counts, key=lambda k: (counts[k], len(k)))
    return next(t for t in texts if key(t) == best)


def parse_count(text):
    """'x401' -> 401, 'X5.46' -> 5.46. Returns None if there is no number."""
    text = text.replace(" ", "")
    if text.lower().endswith("x"):  # the OCR sometimes reads a box upside down: "0001X" -> "X1000"
        text = text[::-1]
    m = re.search(r"(\d+(?:[.,]\d+)?)", text)
    return float(m.group(1).replace(",", ".")) if m else None


def parse_big(text):
    """'24,282,797,583,852' -> number. For '0/224,912,838' returns the first part."""
    first = text.split("/")[0]
    digits = "".join(c for c in first if c.isdigit())
    return float(digits) if digits else None


# ---------- recognising icons ----------
def signature(tile):
    top = tile.crop((2, 2, tile.width - 2, int(tile.height * 0.62))).convert("RGB").resize((6, 6), Image.BILINEAR)
    return [v for px in top.getdata() for v in px]


def distance(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def load_icons():
    return json.load(open(ICONS)) if os.path.exists(ICONS) else {}  # name -> [signature, ...]


def match(sig, icons, thr):
    best, best_d = None, 1e9
    for name, sigs in icons.items():
        for s in sigs:
            d = distance(sig, s)
            if d < best_d:
                best, best_d = name, d
    return (best, best_d) if best_d <= thr else (None, best_d)


def tiles_of(strip, pitch):
    n = int(strip.width / pitch)
    tw = int(pitch) - 2
    return [strip.crop((int(i * pitch), 0, int(i * pitch) + tw, strip.height)) for i in range(n)]


def read_buffs(strip, cfg, icons):
    """Returns ({buff name: count}, [unmatched tiles])."""
    out, unknown = {}, []
    for tile in tiles_of(strip, cfg["tile_pitch"]):
        name, _ = match(signature(tile), icons, cfg["match_threshold"])
        if name is None:
            unknown.append(tile)
            continue
        text = ocr_text(tile.crop((0, int(tile.height * 0.45), tile.width, tile.height)))
        value = parse_count(text)
        out[name] = value if value is not None else 1.0
    return out, unknown


def capture(cfg):
    icons = load_icons()
    buffs, unknown = read_buffs(grab(cfg["buff_region"]), cfg, icons)
    honey = pollen = None
    try:
        honey = parse_big(ocr_text(grab(cfg["honey_region"]), scales=(2, 3)))
        pollen = parse_big(ocr_text(grab(cfg["pollen_region"]), scales=(2, 3)))
    except Exception as e:  # honey/pollen are a bonus
        print("honey/pollen read failed:", e)
    return {"buffs": buffs, "honey": honey, "pollen": pollen}, unknown


def send(cfg, payload):
    req = urllib.request.Request(cfg["pi_url"].rstrip("/") + "/api/ingest", json.dumps(payload).encode(),
                                 {"Content-Type": "application/json", "X-Agent-Key": cfg["key"]})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status


def run_once(cfg):
    payload, unknown = capture(cfg)
    print(time.strftime("%H:%M"), payload, f"({len(unknown)} unrecognised tiles ignored)")
    if payload["buffs"] or payload["honey"]:
        try:
            send(cfg, payload)
        except Exception as e:
            print("Could not reach the Pi:", e)


# ---------- helper commands ----------
def preview(cfg):
    for name in ("buff_region", "honey_region", "pollen_region"):
        pass
    full = ImageGrab.grab()
    d = ImageDraw.Draw(full)
    x, y, w, h = cfg["buff_region"]
    d.rectangle((x, y, x + w, y + h), outline="red", width=2)
    for i in range(int(w / cfg["tile_pitch"]) + 1):
        d.line((x + i * cfg["tile_pitch"], y, x + i * cfg["tile_pitch"], y + h), fill="yellow")
    for k in ("honey_region", "pollen_region"):
        x, y, w, h = cfg[k]
        d.rectangle((x, y, x + w, y + h), outline="lime", width=2)
    path = os.path.join(HERE, "preview.png")
    full.save(path)
    print("Saved", path, "- red box = buff bar, yellow = icon slots, green = honey/pollen. Fix config.json if they don't line up.")
    os.startfile(path) if hasattr(os, "startfile") else None


def label(cfg):
    icons = load_icons()
    _, unknown = read_buffs(grab(cfg["buff_region"]), cfg, icons)
    if not unknown:
        return print("Every icon on screen is already known.")
    os.makedirs(UNKNOWN, exist_ok=True)
    print(f"{len(unknown)} unrecognised tiles. A picture opens for each one; type the buff name "
          "(e.g. 'Mondo Blessing') or just press Enter if it is not a buff.")
    for i, tile in enumerate(unknown):
        p = os.path.join(UNKNOWN, f"tile{i}.png")
        tile.resize((tile.width * 5, tile.height * 5), Image.NEAREST).save(p)
        os.startfile(p) if hasattr(os, "startfile") else print("open", p)
        name = input(f"Tile {i + 1}/{len(unknown)} name: ").strip().lower()
        if name:
            icons.setdefault(name, []).append(signature(tile))
        os.remove(p)
    json.dump(icons, open(ICONS, "w"))
    try:
        os.rmdir(UNKNOWN)
    except OSError:
        pass
    print("Saved. Known buffs:", ", ".join(icons))


if __name__ == "__main__":
    cfg = load_config()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "preview":
        preview(cfg)
    elif cmd == "label":
        label(cfg)
    elif cmd == "once":
        run_once(cfg)
    else:
        print(f"Running every {cfg['interval_min']} min. Ctrl+C to stop.")
        while True:
            run_once(cfg)
            time.sleep(cfg["interval_min"] * 60)
