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
