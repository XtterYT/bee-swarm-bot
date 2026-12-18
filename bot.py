"""Beeswarm hourly report bot. See README.md."""
import csv
import io
import json
import logging
import os
import sqlite3
from datetime import datetime, timedelta, time as dtime, timezone
from zoneinfo import ZoneInfo

import discord
from aiohttp import web
from discord.ext import commands, tasks
from dotenv import load_dotenv

from web import build_app
from report_parser import parse_event, embed_image_url, parse_balloon_convert, is_hourly_report, is_item_report, parse_item_report, parse_report

load_dotenv()
TOKEN = os.environ["DISCORD_TOKEN"]
WATCH_CHANNEL = int(os.environ["WATCH_CHANNEL_ID"])
COMMAND_CHANNEL = int(os.getenv("COMMAND_CHANNEL_ID") or WATCH_CHANNEL)
ALERT_CHANNEL = int(os.getenv("ALERT_CHANNEL_ID") or COMMAND_CHANNEL)
TZ = ZoneInfo(os.getenv("TIMEZONE", "UTC"))
DOWNTIME_MIN = int(os.getenv("DOWNTIME_MINUTES", "75"))
PLANTER_ALERT_PCT = int(os.getenv("PLANTER_ALERT_PERCENT", "95"))
MONDO_ALERT_AFTER = int(os.getenv("MONDO_ZERO_ALERT_AFTER", "3"))  # consecutive reports; 0 = off
SUMMARY_HOUR = int(os.getenv("DAILY_SUMMARY_HOUR", "9"))
DB_PATH = os.getenv("DB_PATH", "beeswarm.db")
# Quiet by default: the bot only collects data and the website shows it.
# Set BOT_REPLIES=true to bring back Discord alerts, the daily summary and !commands.
BOT_REPLIES = os.getenv("BOT_REPLIES", "false").lower() in ("1", "true", "yes")
WEB_PORT = int(os.getenv("WEB_PORT", "8080"))
DASHBOARD_PASSWORD = os.getenv("DASHBOARD_PASSWORD") or None
ROLLING_HOURS = int(os.getenv("ROLLING_HOURS", "24"))  # keep only this many hours of data (0 = keep everything)
AGENT_KEY = os.getenv("AGENT_KEY") or None  # lets the Windows screen reader post data

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("beeswarm")

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS reports (
  message_id INTEGER PRIMARY KEY,
  received_at TEXT NOT NULL,        -- UTC ISO time the bot saw it
  report_time TEXT,                 -- HH:MM:SS shown in the title
  honey_earned REAL, hourly_average REAL, change_pct REAL,
  session_current REAL, session_honey REAL, session_seconds INTEGER,
  gathering_s INTEGER, converting_s INTEGER, travelling_s INTEGER, planter_s INTEGER,
  nectars TEXT, planters TEXT, buffs TEXT   -- JSON
);
CREATE TABLE IF NOT EXISTS items (
  message_id INTEGER, item TEXT, received_at TEXT NOT NULL,
  field TEXT, gather_s INTEGER, gain REAL, total REAL,
  PRIMARY KEY (message_id, item)
);
CREATE TABLE IF NOT EXISTS converts (
  message_id INTEGER PRIMARY KEY, received_at TEXT NOT NULL, seconds INTEGER, honey REAL
);
CREATE TABLE IF NOT EXISTS ocr_samples (
  id INTEGER PRIMARY KEY AUTOINCREMENT, received_at TEXT NOT NULL,
  honey REAL, pollen REAL, buffs TEXT          -- JSON {buff name: count}
);
CREATE TABLE IF NOT EXISTS events (
  message_id INTEGER PRIMARY KEY, received_at TEXT NOT NULL,
  kind TEXT, detail TEXT, field TEXT, polar INTEGER, raw TEXT
);
CREATE INDEX IF NOT EXISTS events_time ON events (received_at);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
""")


try:
    db.execute("ALTER TABLE reports ADD COLUMN image_url TEXT")  # added for the website
    db.commit()
except sqlite3.OperationalError:
    pass  # column already exists


def get_state(key, default=None):
    r = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_state(key, value):
    db.execute("INSERT OR REPLACE INTO state VALUES (?,?)", (key, str(value)))
    db.commit()


def fmt(n):
    if n is None:
        return "?"
    for suffix, size in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs(n) >= size:
            return f"{n / size:.2f}{suffix}"
    return f"{n:.0f}"


def save_report(msg_id, received, r):
    db.execute(
        "INSERT OR REPLACE INTO reports (message_id, received_at, report_time, honey_earned, hourly_average, change_pct,"
        " session_current, session_honey, session_seconds, gathering_s, converting_s, travelling_s, planter_s,"
        " nectars, planters, buffs) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (msg_id, received.isoformat(), r["report_time"], r["honey_earned"],
         r["hourly_average"], r["change_pct"], r["session_current"], r["session_honey"],
         r["session_seconds"], r["gathering_s"], r["converting_s"], r["travelling_s"],
         r["planter_s"], json.dumps(r["nectars"]), json.dumps(r["planters"]),
         json.dumps(r["buffs"])))
    db.commit()


intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)


async def alert(text):
    ch = bot.get_channel(ALERT_CHANNEL)
    if ch and BOT_REPLIES:
        await ch.send(text)
    log.warning(text)


async def handle_message(message: discord.Message, backfill=False):
    if message.channel.id != WATCH_CHANNEL or message.author == bot.user:
        return
    for embed in message.embeds:
        d = embed.to_dict()
        ev = parse_event(d)
        if ev:  # every macro status line becomes a timeline event
            db.execute("INSERT OR REPLACE INTO events VALUES (?,?,?,?,?,?,?)",
                       (message.id, message.created_at.astimezone(timezone.utc).isoformat(), ev["kind"],
                        ev["detail"], ev["field"], int(ev["polar"]), ev["raw"]))
            db.commit()
        if is_item_report(d):
            ir = parse_item_report(d)
            if ir:
                received = message.created_at.astimezone(timezone.utc).isoformat()
                db.executemany("INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?,?)",
                               [(message.id, i["item"], received, ir["field"], ir["gather_s"], i["gain"], i["total"])
                                for i in ir["items"]])
                db.commit()
                log.info("Saved item report: %s, %d items", ir["field"], len(ir["items"]))
            continue
        bc = parse_balloon_convert(d)
        if bc:
            db.execute("INSERT OR REPLACE INTO converts VALUES (?,?,?,?)",
                       (message.id, message.created_at.astimezone(timezone.utc).isoformat(), bc["seconds"], bc["honey"]))
            db.commit()
            continue
        if not is_hourly_report(d):
            continue
        r = parse_report(d)
        if not r:
            continue
        received = message.created_at.astimezone(timezone.utc)
        is_new = db.execute("SELECT 1 FROM reports WHERE message_id=?", (message.id,)).fetchone() is None
        save_report(message.id, received, r)
        db.execute("UPDATE reports SET image_url=? WHERE message_id=?", (embed_image_url(d), message.id))
        db.commit()
        log.info("Saved hourly report %s (%s)", r["report_time"], fmt(r["honey_earned"]))
        if is_new and not backfill:  # old history must not trigger alerts
            set_state("downtime_alerted", "0")
            await check_alerts(r)


backfilling = False


async def backfill():
    """On start-up, read the last ROLLING_HOURS of the channel so the site is full straight away."""
    global backfilling
    if backfilling:
        return
    backfilling = True
    try:
        ch = bot.get_channel(WATCH_CHANNEL) or await bot.fetch_channel(WATCH_CHANNEL)
        after = datetime.now(timezone.utc) - timedelta(hours=ROLLING_HOURS or 24)
        n = 0
        async for m in ch.history(after=after, limit=None, oldest_first=True):
            await handle_message(m, backfill=True)
            n += 1
            if n % 500 == 0:
                log.info("Backfill: %d messages read...", n)
        log.info("Backfill finished: %d messages from the last %dh", n, ROLLING_HOURS or 24)
    except Exception:
        log.exception("Backfill failed (does the bot have Read Message History in the channel?)")
    finally:
        backfilling = False


async def check_alerts(r):
    # Planters: alert once when one reaches the threshold, re-arm when it drops.
    full = json.loads(get_state("full_planters", "[]"))
    now_full = []
    for name, pct in r["planters"].items():
        if pct >= PLANTER_ALERT_PCT:
            now_full.append(name)
            if name not in full:
                await alert(f"🌱 **{name.title()} planter is at {pct}%** - go collect it!")
    set_state("full_planters", json.dumps(now_full))

    # Mondo Blessing: alert when 0x for N reports in a row.
    mondo = r["buffs"].get("mondo blessing")
    streak = int(get_state("mondo_zero_streak", "0"))
    streak = streak + 1 if mondo == 0 else 0
    set_state("mondo_zero_streak", streak)
    if MONDO_ALERT_AFTER and streak == MONDO_ALERT_AFTER:
        await alert(f"⚠️ Mondo Blessing has been **0x** for {streak} reports in a row.")


web_runner = None


def prune_old():
    """Rolling window: delete everything older than ROLLING_HOURS."""
    if not ROLLING_HOURS:
        return
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=ROLLING_HOURS)).isoformat()
    n = 0
    for table in ("reports", "items", "converts", "ocr_samples", "events"):
        n += db.execute(f"DELETE FROM {table} WHERE received_at < ?", (cutoff,)).rowcount
    db.commit()
    if n:
        log.info("Rolling window: removed %d rows older than %dh", n, ROLLING_HOURS)


@tasks.loop(hours=1)
async def prune_task():
    prune_old()


@bot.event
async def on_ready():
    log.info("Logged in as %s", bot.user)
    global web_runner
    if web_runner is None:
        web_runner = web.AppRunner(build_app(db, DOWNTIME_MIN, DASHBOARD_PASSWORD, AGENT_KEY))
        await web_runner.setup()
        await web.TCPSite(web_runner, "0.0.0.0", WEB_PORT).start()
        log.info("Dashboard running on port %d", WEB_PORT)
    bot.loop.create_task(backfill())
    if not prune_task.is_running():
        prune_task.start()
    if not downtime_check.is_running():
        downtime_check.start()
    if not daily_summary.is_running():
        daily_summary.start()


@bot.event
async def on_message(message):
    await handle_message(message)
    if BOT_REPLIES and message.channel.id == COMMAND_CHANNEL:  # commands only work in the command channel
        await bot.process_commands(message)


@bot.event
async def on_message_edit(before, after):
    await handle_message(after)  # embeds sometimes appear via an edit


@tasks.loop(minutes=5)
async def downtime_check():
    row = db.execute("SELECT MAX(received_at) AS t FROM reports").fetchone()
    if not row["t"]:
        return
    last = datetime.fromisoformat(row["t"])
    gap = (datetime.now(timezone.utc) - last).total_seconds() / 60
    if gap > DOWNTIME_MIN and get_state("downtime_alerted") != "1":
        set_state("downtime_alerted", "1")
        await alert(f"🚨 No hourly report for **{int(gap)} minutes**. The macro may have stopped or crashed.")


def summary_text(hours=24):
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    rows = db.execute("SELECT * FROM reports WHERE received_at>=? ORDER BY received_at", (since,)).fetchall()
    if not rows:
        return f"No hourly reports in the last {hours}h."
    honey = [r["honey_earned"] for r in rows if r["honey_earned"] is not None]
    best = max(rows, key=lambda r: r["honey_earned"] or 0)
    worst = min(rows, key=lambda r: r["honey_earned"] or 0)
    def avg(col):
        v = [r[col] for r in rows if r[col] is not None]
        return sum(v) / len(v) if v else 0
    def mins(s):
        return f"{s / 60:.0f}m"
    lines = [
        f"📊 **Summary, last {hours}h**",
        f"Reports: {len(rows)} / {hours} expected ({hours - len(rows)} missing)" if hours == 24 else f"Reports: {len(rows)}",
        f"Total honey: **{fmt(sum(honey))}**  |  Average/hr: **{fmt(sum(honey) / len(honey))}**",
        f"Best hour: {fmt(best['honey_earned'])} ({best['report_time']})  |  Worst: {fmt(worst['honey_earned'])} ({worst['report_time']})",
        f"Avg time/hr: gathering {mins(avg('gathering_s'))}, converting {mins(avg('converting_s'))}, "
        f"travelling {mins(avg('travelling_s'))}, planter {mins(avg('planter_s'))}",
    ]
    mondo = [json.loads(r["buffs"]).get("mondo blessing") for r in rows]
    mondo = [m for m in mondo if m is not None]
    if mondo:
        lines.append(f"Mondo Blessing 0x in {sum(1 for m in mondo if m == 0)}/{len(mondo)} reports")
    lines += item_lines(hours)
    return "\n".join(lines)


def item_lines(hours):
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    rows = db.execute("SELECT item, SUM(gain) g FROM items WHERE received_at>=? GROUP BY item ORDER BY g DESC", (since,)).fetchall()
    if not rows:
        return []
    trips = db.execute("SELECT COUNT(DISTINCT message_id) n, AVG(gather_s) a FROM items WHERE received_at>=?", (since,)).fetchone()
    out = [f"🎒 **Items gained** ({trips['n']} gather trips, avg {trips['a'] / 60:.1f}m each)"] if trips["a"] else [f"🎒 **Items gained** ({trips['n']} gather trips)"]
    out.append(", ".join(f"{r['item']} +{fmt(r['g'])}" for r in rows))
    fields = db.execute("SELECT field, COUNT(DISTINCT message_id) n FROM items WHERE received_at>=? GROUP BY field ORDER BY n DESC", (since,)).fetchall()
    out.append("Trips per field: " + ", ".join(f"{r['field']} {r['n']}" for r in fields))
    return out


@bot.command(name="items")
async def items_cmd(ctx, hours: int = 24):
    """!items [hours] - items gained and current totals."""
    hours = max(1, min(hours, 720))
    lines = item_lines(hours)
    if not lines:
        return await ctx.send(f"No item reports in the last {hours}h.")
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    rows = db.execute("""SELECT i.item, SUM(i.gain) g, (SELECT total FROM items x WHERE x.item=i.item
                         ORDER BY x.received_at DESC LIMIT 1) t FROM items i WHERE i.received_at>=?
                         GROUP BY i.item ORDER BY g DESC""", (since,)).fetchall()
    table = "\n".join(f"{r['item']:<16} +{fmt(r['g']):>8}   total {fmt(r['t'])}" for r in rows)
    await ctx.send(f"{lines[0]}\n```\n{table}\n```{lines[2]}")


@tasks.loop(time=dtime(hour=SUMMARY_HOUR, minute=0, tzinfo=TZ))
async def daily_summary():
    ch = bot.get_channel(ALERT_CHANNEL)
    if ch and BOT_REPLIES:
        await ch.send(summary_text(24))


@bot.command(name="summary")
async def summary_cmd(ctx, hours: int = 24):
    """!summary [hours]"""
    await ctx.send(summary_text(max(1, min(hours, 720))))


@bot.command(name="export")
async def export_cmd(ctx):
    """!export - sends all data as a CSV file."""
    rows = db.execute("SELECT * FROM reports ORDER BY received_at").fetchall()
    nectars, planters, buffs = set(), set(), set()
    for r in rows:
        nectars |= set(json.loads(r["nectars"] or "{}"))
        planters |= set(json.loads(r["planters"] or "{}"))
        buffs |= set(json.loads(r["buffs"] or "{}"))
    base = [k for k in rows[0].keys() if k not in ("nectars", "planters", "buffs", "message_id")] if rows else []
    cols = base + [f"nectar_{n}" for n in sorted(nectars)] + [f"planter_{n}" for n in sorted(planters)] \
        + [f"buff_{n}" for n in sorted(buffs)]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows:
        n, p, b = (json.loads(r[k] or "{}") for k in ("nectars", "planters", "buffs"))
        w.writerow([r[c] for c in base] + [n.get(x) for x in sorted(nectars)]
                   + [p.get(x) for x in sorted(planters)] + [b.get(x) for x in sorted(buffs)])
    await ctx.send("Here is all your data:", file=discord.File(
        io.BytesIO(buf.getvalue().encode()), filename="beeswarm_reports.csv"))


def make_graph(hours):
    """Draw honey/hour, nectars and activity split to a PNG. Returns bytes or None."""
    import matplotlib
    matplotlib.use("Agg")  # no screen needed (works on the Pi)
    import matplotlib.pyplot as plt

    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    rows = db.execute("SELECT * FROM reports WHERE received_at>=? ORDER BY received_at", (since,)).fetchall()
    if not rows:
        return None
    t = [datetime.fromisoformat(r["received_at"]).astimezone(TZ) for r in rows]
    width = 0.03 if hours <= 48 else 0.5 * len(rows) ** -0.2 * 0.1
    fig, ax = plt.subplots(3, 1, figsize=(11, 10), sharex=True, constrained_layout=True)

    ax[0].bar(t, [(r["honey_earned"] or 0) / 1e12 for r in rows], width=width, color="#e0a800")
    ax[0].set_ylabel("Honey per hour (T)")
    ax[0].set_title(f"Last {hours}h - {len(rows)} reports")
    ax[0].grid(alpha=0.3)

    names = sorted({n for r in rows for n in json.loads(r["nectars"] or "{}")})
    for n in names:
        ax[1].plot(t, [json.loads(r["nectars"] or "{}").get(n) for r in rows], marker="o", ms=3, label=n.title())
    ax[1].set_ylabel("Nectar %")
    ax[1].set_ylim(0, 105)
    ax[1].legend(ncol=5, fontsize=8, loc="lower center")
    ax[1].grid(alpha=0.3)

    bottom = [0] * len(rows)
    for col, label, color in (("gathering_s", "Gathering", "#4caf50"), ("converting_s", "Converting", "#ff9800"),
                              ("travelling_s", "Travelling", "#2196f3"), ("planter_s", "Planter", "#9c27b0")):
        vals = [(r[col] or 0) / 60 for r in rows]
        ax[2].bar(t, vals, width=width, bottom=bottom, label=label, color=color)
        bottom = [b + v for b, v in zip(bottom, vals)]
    ax[2].set_ylabel("Minutes per hour")
    ax[2].legend(ncol=4, fontsize=8, loc="lower center")
    fig.autofmt_xdate()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=90)
    plt.close(fig)
    return buf.getvalue()


def make_items_graph(hours):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    rows = db.execute("SELECT item, SUM(gain) g FROM items WHERE received_at>=? GROUP BY item ORDER BY g", (since,)).fetchall()
    if not rows:
        return None
    fig, ax = plt.subplots(figsize=(8, 0.5 * len(rows) + 1.5), constrained_layout=True)
    ax.barh([r["item"] for r in rows], [r["g"] for r in rows], color="#4caf50")
    ax.set_title(f"Items gained, last {hours}h")
    ax.grid(axis="x", alpha=0.3)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=90)
    plt.close(fig)
    return buf.getvalue()


@bot.command(name="graph")
async def graph_cmd(ctx, hours: int = 24):
    """!graph [hours] - honey, nectars and activity chart."""
    hours = max(1, min(hours, 720))
    async with ctx.typing():
        png = await bot.loop.run_in_executor(None, make_graph, hours)
    if png is None:
        return await ctx.send(f"No reports in the last {hours}h.")
    files = [discord.File(io.BytesIO(png), filename="beeswarm_graph.png")]
    ipng = await bot.loop.run_in_executor(None, make_items_graph, hours)
    if ipng:
        files.append(discord.File(io.BytesIO(ipng), filename="beeswarm_items.png"))
    await ctx.send(files=files)


@bot.command(name="status")
async def status_cmd(ctx):
    """!status - latest report."""
    r = db.execute("SELECT * FROM reports ORDER BY received_at DESC LIMIT 1").fetchone()
    if not r:
        return await ctx.send("No reports saved yet.")
    await ctx.send(f"Last report [{r['report_time']}]: {fmt(r['honey_earned'])} honey, "
                   f"planters {r['planters']}, buffs {r['buffs']}")


bot.run(TOKEN)
