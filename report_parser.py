"""Turns a Revolution Macro "Hourly Report" embed into a plain dict.

Works on the embed as a dict (discord.Embed.to_dict()), so it can be tested
without Discord.
"""
import re

TITLE_RE = re.compile(r"\[(\d{1,2}:\d{2}:\d{2})\]\s*Hourly Report", re.I)
EMOJI_MARKUP = re.compile(r"<a?:\w+:\d+>")
SUFFIXES = {"": 1, "K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12, "QA": 1e15,
            "QI": 1e18, "SX": 1e21, "SP": 1e24, "OC": 1e27, "NO": 1e30}


def clean(text: str) -> str:
    text = EMOJI_MARKUP.sub("", text or "")
    return text.replace("**", "").replace("__", "").replace("*", "")


def parse_number(text):
    """'1.295T' -> 1295000000000.0 ; '10,067,100,864,036' -> that number."""
    if text is None:
        return None
    m = re.search(r"([\d,]*\.?\d+)\s*([A-Za-z]{0,2})", text)
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    return num * SUFFIXES.get(m.group(2).upper(), 1)


def parse_duration(text):
    """'1h44m' / '41m37s' / '1m10s' -> seconds."""
    if text is None:
        return None
    total, found = 0, False
    for val, unit in re.findall(r"(\d+)\s*([dhms])", text):
        found = True
        total += int(val) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
    return total if found else None


def is_hourly_report(embed: dict) -> bool:
    return bool(TITLE_RE.search(clean(embed.get("title", "")))
                or TITLE_RE.search(clean(embed.get("description", ""))))


def parse_report(embed: dict):
    """Returns a dict, or None if this embed is not an hourly report."""
    title = clean(embed.get("title", "")) + " " + clean(embed.get("description", ""))
    m = TITLE_RE.search(title)
    if not m:
        return None

    fields = {}
    for f in embed.get("fields", []):
        name = re.sub(r"[^A-Za-z]", "", clean(f.get("name", ""))).lower()
        fields[name] = clean(f.get("value", ""))

    def kv(block):
        out = {}
        for line in block.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                out[re.sub(r"[^A-Za-z ]", "", k).strip().lower()] = v.strip()
        return out

    hourly = kv(fields.get("hourly", ""))
    session = kv(fields.get("session", ""))
    activity = kv(fields.get("activity", ""))

    def pct_map(block):
        return {k.strip().lower(): int(v) for k, v in
                re.findall(r"([A-Za-z][A-Za-z ]*?):\s*(\d+)\s*%", block)}

    buffs = {k.strip().lower(): float(v) for k, v in
             re.findall(r"([A-Za-z][A-Za-z ]*?):\s*([\d.]+)\s*x", fields.get("buffs", ""), re.I)}

    change = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", hourly.get("change", ""))
    return {
        "report_time": m.group(1),
        "honey_earned": parse_number(hourly.get("honey earned")),
        "hourly_average": parse_number(hourly.get("hourly average")),
        "change_pct": float(change.group(1)) if change else None,
        "session_current": parse_number(session.get("current")),
        "session_honey": parse_number(session.get("session")),
        "session_seconds": parse_duration(session.get("duration")),
        "gathering_s": parse_duration(activity.get("gathering")),
        "converting_s": parse_duration(activity.get("converting")),
        "travelling_s": parse_duration(activity.get("travelling")),
        "planter_s": parse_duration(activity.get("planter")),
        "nectars": pct_map(fields.get("nectar", "")),
        "planters": pct_map(fields.get("planters", "")),
        "buffs": buffs,
    }


ITEM_TITLE_RE = re.compile(r"Item Report\s*[-\u2013\u2014:]\s*(.+)", re.I)


def is_item_report(embed: dict) -> bool:
    return bool(ITEM_TITLE_RE.search(clean(embed.get("title", ""))))


def parse_item_report(embed: dict):
    """'Item Report - Pine Tree' -> {field, gather_s, items: [{item, gain, total}]} or None."""
    m = ITEM_TITLE_RE.search(clean(embed.get("title", "")))
    if not m:
        return None
    field = re.sub(r"[^A-Za-z' ]", "", m.group(1)).strip()

    items = []
    cols = {re.sub(r"[^a-z]", "", clean(f.get("name", "")).lower()): clean(f.get("value", "")).splitlines()
            for f in embed.get("fields", [])}
    if "item" in cols and "gain" in cols:
        names, gains = cols["item"], cols["gain"]
        totals = cols.get("total", [])
        for i, name in enumerate(names):
            gain = re.search(r"[+-]?[\d,.]+\s*[A-Za-z]{0,2}", gains[i]) if i < len(gains) else None
            items.append({"item": name.strip(),
                          "gain": parse_number(gain.group(0)) if gain else None,
                          "total": parse_number(totals[i]) if i < len(totals) else None})
    else:  # fallback: table written as text lines "Blueberry +59 86.84K"
        text = clean(embed.get("description", ""))
        for line in text.splitlines():
            lm = re.match(r"\s*([A-Za-z][A-Za-z' ]*?)\s+\+?(-?[\d,.]+[A-Za-z]{0,2})\s+([\d,.]+[A-Za-z]{0,2})\s*$", line)
            if lm and lm.group(1).lower() != "item":
                items.append({"item": lm.group(1), "gain": parse_number(lm.group(2)),
                              "total": parse_number(lm.group(3))})
    if not items:
        return None
    footer = clean((embed.get("footer") or {}).get("text", ""))
    dur = re.search(r"Gather Duration:\s*(.+)", footer, re.I)
    return {"field": field, "gather_s": parse_duration(dur.group(1)) if dur else None,
            "items": [i for i in items if i["item"] and i["gain"] is not None]}


CONVERT_RE = re.compile(r"Finished Converting:\s*(\d+):(\d+)", re.I)
BALLOON_RE = re.compile(r"Balloon Honey:\s*([\d.,]+\s*[A-Za-z]{0,2})", re.I)


def parse_balloon_convert(embed: dict):
    """'[23:01:05] Finished Converting: 00:59' + 'Balloon Honey: 197.4B' -> dict or None."""
    parts = [embed.get("title", ""), embed.get("description", "")]
    parts += [f.get("name", "") + " " + f.get("value", "") for f in embed.get("fields", [])]
    text = clean("\n".join(parts))
    m, h = CONVERT_RE.search(text), BALLOON_RE.search(text)
    if not (m and h):
        return None
    return {"seconds": int(m.group(1)) * 60 + int(m.group(2)), "honey": parse_number(h.group(1))}


def embed_image_url(embed: dict):
    img = embed.get("image") or {}
    return img.get("url")


EVENT_RE = re.compile(r"^\s*\[(\d{1,2}:\d{2}:\d{2})\]\s*(.+?)\s*$", re.S)


def parse_event(embed: dict):
    """Any macro status line like '[08:53:10] Travelling To: Submit Polar Bear Quest (Polar Bear)'.

    Returns {kind, detail, field, polar, raw} or None. Kinds: travel, travel_polar, polar_submit,
    gather_start, gather_progress, kill_start, kill_done, no_bugs, reset, converting, convert_done,
    buff, backpack, gather_done, other.
    """
    text = clean(embed.get("title", "")) or clean(embed.get("description", ""))
    m = EVENT_RE.match(text.splitlines()[0] if text else "")
    if not m:
        return None
    body = m.group(2).strip()
    low = body.lower()
    polar = "(polar bear)" in low
    ev = {"kind": "other", "detail": body, "field": None, "polar": polar, "raw": body}

    def mm(pat):
        return re.match(pat, body, re.I)

    if mm(r"Travell?ing To:\s*Submit Polar Bear Quest"):
        ev.update(kind="polar_submit", detail="Submit Polar Bear Quest", polar=True)
    elif (t := mm(r"Travell?ing To:\s*(.+)")):
        detail = re.sub(r"\s*\(Polar Bear\)\s*$", "", t.group(1), flags=re.I)
        ev.update(kind="travel_polar" if polar else "travel", detail=detail)
        k = re.search(r"in\s+(.+)$", detail)
        if k:
            ev["field"] = k.group(1)
    elif (t := mm(r"Gathering\s+(.+?):\s*(\d+:\d+)/(\d+:\d+)")):
        ev.update(kind="gather_progress", field=t.group(1), detail=f"{t.group(2)}/{t.group(3)}")
    elif (t := mm(r"Gathering Finished:\s*(.+)")):
        ev.update(kind="gather_done", detail=t.group(1))
    elif (t := mm(r"Gathering:\s*(.+)")):
        ev.update(kind="gather_start", field=t.group(1), detail=t.group(1))
    elif (t := mm(r"Killing Bug:\s*(.+)")):
        ev.update(kind="kill_start", detail=t.group(1))
    elif (t := mm(r"Bug Killed:\s*(.+)")):
        ev.update(kind="kill_done", detail=t.group(1))
    elif mm(r"No Bugs Detected"):
        ev.update(kind="no_bugs", detail="No bugs")
    elif (t := mm(r"Resetting Character:?\s*(.*)")):
        ev.update(kind="reset", detail=t.group(1) or "reset")
    elif mm(r"Finished Converting"):
        ev.update(kind="convert_done", detail=body)
    elif (t := mm(r"Converting\s*(.*)")):
        ev.update(kind="converting", detail=t.group(1) or "Converting")
    elif (t := mm(r"Buff:\s*(.+)")):
        ev.update(kind="buff", detail=t.group(1))
    elif (t := mm(r"Backpack Full:\s*(\d+)")):
        ev.update(kind="backpack", detail=t.group(1) + "%")
    return ev
