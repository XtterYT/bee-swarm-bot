"""Dashboard web server (runs inside the bot process). Serves static/index.html + a JSON API."""
import base64
import hmac
import json
import os
from datetime import datetime, timedelta, timezone

from aiohttp import web

HERE = os.path.dirname(os.path.abspath(__file__))
ACT = ("gathering_s", "converting_s", "travelling_s", "planter_s")


def _j(v):
    return json.loads(v) if v else {}


def _iso(s):
    return datetime.fromisoformat(s)


def _since(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat() if days else "0"


def split_sessions(rows):
    """A new session starts when the session timer goes backwards. Returns list of durations (s)."""
    out, prev = [], None
    for r in rows:
        s = r["session_seconds"] or 0
        if prev is None or s < prev - 60:
            out.append(s)
        else:
            out[-1] = max(out[-1], s)
        prev = s
    return out


CAT_OF = {"travel": "travelling", "gather_start": "gathering", "gather_progress": "gathering",
          "converting": "converting"}
CATS = ("gathering", "polar", "converting", "travelling", "combat", "other")


def activity_segments(evs, cap=1200):
    """Turn the event stream into (start, seconds, category). Each categorised event lasts until the next
    categorised event (max `cap` s, so macro downtime is not counted)."""
    marks, polar = [], False
    for e in evs:
        k = e["kind"]
        if k in ("travel_polar", "polar_submit"):
            polar, cat = True, "polar"
        elif k in CAT_OF:
            polar, cat = False, CAT_OF[k]
        elif k in ("kill_start", "kill_done", "no_bugs"):
            cat = "polar" if polar else "combat"
        elif k == "reset":
            cat = "polar" if polar else "other"
        elif k == "convert_done":
            polar, cat = False, "travelling"
        else:
            continue  # buff / backpack / gather_done lines do not change what you are doing
        marks.append((_iso(e["received_at"]), cat))
    out = []
    for (t, cat), nxt in zip(marks, marks[1:] + [None]):
        secs = min(cap, (nxt[0] - t).total_seconds()) if nxt else 0
        if secs > 0:
            out.append((t, secs, cat))
    return out


def hour_floor(dt):
    return dt.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)


def build_app(db, downtime_min=75, password=None, agent_key=None):
    def rows_since(table, days, order="received_at"):
        return db.execute(f"SELECT * FROM {table} WHERE received_at>=? ORDER BY {order}", (_since(days),)).fetchall()

    @web.middleware
    async def auth(request, handler):
        if password and request.path != "/api/ingest":  # ingest has its own key
            ok = False
            h = request.headers.get("Authorization", "")
            if h.startswith("Basic "):
                try:
                    given = base64.b64decode(h[6:]).decode().split(":", 1)[1]
                    ok = hmac.compare_digest(given, password)
                except Exception:
                    ok = False
            if not ok:
                return web.Response(status=401, headers={"WWW-Authenticate": 'Basic realm="Beeswarm"'})
        return await handler(request)

    async def index(request):
        return web.FileResponse(os.path.join(HERE, "static", "index.html"))

    def account_status():
        last = db.execute("SELECT MAX(received_at) t FROM reports").fetchone()["t"]
        if not last:
            return {"status": "waiting", "last_heard_s": None}
        age = (datetime.now(timezone.utc) - _iso(last)).total_seconds()
        return {"status": "running" if age < downtime_min * 60 else "stopped", "last_heard_s": int(age)}

    def core_stats(days):
        rows = rows_since("reports", days)
        n = len(rows)
        honey = sum(r["honey_earned"] or 0 for r in rows)
        act = {k: sum(r[k] or 0 for r in rows) for k in ACT}
        total_s = n * 3600
        other = max(0, total_s - sum(act.values()))
        sess = split_sessions(rows)
        crashes = 0
        for a, b in zip(rows, rows[1:]):
            if (_iso(b["received_at"]) - _iso(a["received_at"])).total_seconds() > downtime_min * 60:
                crashes += 1
        bl = db.execute("SELECT COUNT(*) n, COALESCE(SUM(honey),0) h FROM converts WHERE received_at>=?",
                        (_since(days),)).fetchone()
        return {
            "reports": n, "honey": honey,
            "honey_per_hour": honey / n if n else 0,
            "time_s": total_s, "activity_s": {**{k[:-2]: v for k, v in act.items()}, "other": other},
            "sessions": len(sess), "avg_session_s": sum(sess) / len(sess) if sess else 0,
            "crashes": crashes,
            "balloons": {"count": bl["n"], "honey": bl["h"], "avg": bl["h"] / bl["n"] if bl["n"] else 0},
        }

    def items_stats(days):
        since = _since(days)
        rows = db.execute("""SELECT item, SUM(gain) gain, (SELECT total FROM items x WHERE x.item=i.item
                             ORDER BY x.received_at DESC LIMIT 1) total FROM items i
                             WHERE received_at>=? GROUP BY item ORDER BY gain DESC""", (since,)).fetchall()
        fields = db.execute("""SELECT field, COUNT(DISTINCT message_id) trips, AVG(gather_s) avg_s FROM items
                               WHERE received_at>=? GROUP BY field ORDER BY trips DESC""", (since,)).fetchall()
        return {"items": [dict(r) for r in rows], "fields": [dict(r) for r in fields]}

    def latest():
        r = db.execute("SELECT * FROM reports ORDER BY received_at DESC LIMIT 1").fetchone()
        if not r:
            return None
        return {"received_at": r["received_at"], "report_time": r["report_time"], "honey": r["honey_earned"],
                "change_pct": r["change_pct"], "nectars": _j(r["nectars"]), "planters": _j(r["planters"]),
                "buffs": _j(r["buffs"]), "image_url": r["image_url"], "session_s": r["session_seconds"],
                "session_current": r["session_current"]}

    def events_between(start, end):
        return db.execute("SELECT * FROM events WHERE received_at>? AND received_at<=? ORDER BY received_at",
                          (start, end)).fetchall()

    def polar_info(start, end):
        rows = db.execute("SELECT received_at FROM events WHERE kind='polar_submit' AND received_at>? AND received_at<=? "
                          "ORDER BY received_at", (start, end)).fetchall()
        return [r["received_at"] for r in rows]

    async def api_overview(request):
        d = core_stats(0)
        end = datetime.now(timezone.utc)
        evs = events_between((end - timedelta(hours=48)).isoformat(), end.isoformat())
        totals = {c: 0 for c in CATS}
        for _, secs, cat in activity_segments(evs):
            totals[cat] += secs
        recent = db.execute("SELECT received_at, kind, raw, polar FROM events ORDER BY received_at DESC LIMIT 14").fetchall()
        polar = polar_info("0", end.isoformat())
        return web.json_response({"account": account_status(), "stats": d, "latest": latest(),
                                  "event_activity_s": totals, "recent_events": [dict(r) for r in recent],
                                  "polar": {"count": len(polar), "last": polar[-1] if polar else None},
                                  **items_stats(0)})

    async def api_analytics(request):
        days = int(request.query.get("days", "0"))
        rows = rows_since("reports", days)
        nect, buffs = {}, {}
        for r in rows:
            for k, v in _j(r["nectars"]).items():
                nect.setdefault(k, []).append(v)
            for k, v in _j(r["buffs"]).items():
                buffs.setdefault(k, []).append(v)
        avg = lambda xs: sum(xs) / len(xs)
        best = max(rows, key=lambda r: r["honey_earned"] or 0) if rows else None
        return web.json_response({
            "stats": core_stats(days), **items_stats(days),
            "nectar_avg": {k: avg(v) for k, v in nect.items()},
            "buff_avg": {k: avg(v) for k, v in buffs.items()},
            "buff_zero_pct": {k: 100 * sum(1 for x in v if x == 0) / len(v) for k, v in buffs.items()},
            "best_hour": {"honey": best["honey_earned"], "at": best["received_at"]} if best else None,
        })

    async def api_graphs(request):
        hours = max(1, min(int(request.query.get("hours", "24")), 24 * 90))
        end = request.query.get("end")
        end_dt = _iso(end) if end else datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(hours=hours)
        rows = db.execute("SELECT * FROM reports WHERE received_at>? AND received_at<=? ORDER BY received_at",
                          (start_dt.isoformat(), end_dt.isoformat())).fetchall()
        pts = [{"t": r["received_at"], "honey": r["honey_earned"], "gathering": r["gathering_s"],
                "converting": r["converting_s"], "travelling": r["travelling_s"], "planter": r["planter_s"],
                "nectars": _j(r["nectars"]), "buffs": _j(r["buffs"]), "planters": _j(r["planters"])} for r in rows]
        evs = events_between(start_dt.isoformat(), end_dt.isoformat())
        hours_list, h = [], hour_floor(start_dt)
        while h <= end_dt:
            hours_list.append(h)
            h += timedelta(hours=1)
        tl = {h: {c: 0.0 for c in CATS} for h in hours_list}
        for t, secs, cat in activity_segments(evs):
            while secs > 0:  # split a segment that crosses an hour boundary
                hf = hour_floor(t)
                part = min(secs, (hf + timedelta(hours=1) - t).total_seconds())
                if hf in tl:
                    tl[hf][cat] += part / 60
                t, secs = t + timedelta(seconds=part), secs - part
        timeline = [{"t": h.isoformat(), **{c: round(v, 2) for c, v in tl[h].items()}} for h in hours_list]
        polar_times = polar_info(start_dt.isoformat(), end_dt.isoformat())
        pb = {h: 0 for h in hours_list}
        for t in polar_times:
            k = hour_floor(_iso(t))
            if k in pb:
                pb[k] += 1
        polar_hourly = [{"t": h.isoformat(), "n": n} for h, n in pb.items()]
        daily = db.execute("""SELECT substr(received_at,1,10) d, SUM(gain) g FROM items
                              WHERE received_at>? AND received_at<=? GROUP BY d ORDER BY d""",
                           (start_dt.isoformat(), end_dt.isoformat())).fetchall()
        ocr = db.execute("SELECT received_at t, honey, pollen, buffs FROM ocr_samples WHERE received_at>? AND received_at<=? ORDER BY received_at",
                         (start_dt.isoformat(), end_dt.isoformat())).fetchall()
        ocr = [{"t": r["t"], "honey": r["honey"], "pollen": r["pollen"], "buffs": _j(r["buffs"])} for r in ocr]
        return web.json_response({"start": start_dt.isoformat(), "end": end_dt.isoformat(), "points": pts, "ocr": ocr,
                                  "timeline": timeline, "polar_times": polar_times, "polar_hourly": polar_hourly,
                                  "latest": latest(), "items_daily": [dict(r) for r in daily]})

    async def api_ingest(request):
        if not agent_key:
            return web.json_response({"error": "AGENT_KEY is not set on the Pi"}, status=403)
        if not hmac.compare_digest(request.headers.get("X-Agent-Key", ""), agent_key):
            return web.json_response({"error": "bad key"}, status=401)
        try:
            data = await request.json()
            buffs = {str(k).lower(): float(v) for k, v in (data.get("buffs") or {}).items()}
            honey = float(data["honey"]) if data.get("honey") is not None else None
            pollen = float(data["pollen"]) if data.get("pollen") is not None else None
        except (ValueError, TypeError, KeyError):
            return web.json_response({"error": "bad data"}, status=400)
        db.execute("INSERT INTO ocr_samples (received_at, honey, pollen, buffs) VALUES (?,?,?,?)",
                   (datetime.now(timezone.utc).isoformat(), honey, pollen, json.dumps(buffs)))
        db.commit()
        return web.json_response({"ok": True})

    app = web.Application(middlewares=[auth])
    app.add_routes([web.get("/", index), web.get("/api/overview", api_overview),
                    web.get("/api/analytics", api_analytics), web.get("/api/graphs", api_graphs),
                    web.post("/api/ingest", api_ingest)])
    return app
