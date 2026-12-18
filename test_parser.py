from report_parser import parse_report, is_hourly_report
embed = {"title": "[22:00:00] Hourly Report", "fields": [
 {"name": "Hourly", "value": "<:honey:1> **Honey Earned:** 1.295T ▼\n<:honey:1> **Hourly Average:** 1.295T ▲\n<:c:2> **Change:** +0.00%"},
 {"name": "Session", "value": "**Current:** 10.06T\n**Session:** 1.755T\n**Duration:** 1h44m"},
 {"name": "Activity", "value": "<:g:1> Gathering: 41m37s\n<:g:1> Converting: 5m55s\n<:g:1> Travelling: 8m43s\nPlanter: 1m10s"},
 {"name": "Nectar", "value": "<:n:1> Comforting: 87%\nMotivating: 84%\nRefreshing: 87%\nSatisfying: 97%\nInvigorating: 29%"},
 {"name": "Planters", "value": "<:p:1> Pesticide: 31% <:x:1> <:y:2>\nRed Clay: 12% <:x:1>\nTacky: 15% <:x:1>"},
 {"name": "Buffs", "value": "Balloon Blessing: 42x\nMondo Blessing: 0x\nBubble Bloat: 6.00x\nTide Blessing: 1.20x\nWealth Clock: 5x"}]}
r = parse_report(embed)
assert is_hourly_report(embed)
assert r["honey_earned"] == 1.295e12 and r["change_pct"] == 0.0
assert r["session_seconds"] == 6240 and r["gathering_s"] == 2497 and r["planter_s"] == 70
assert r["planters"] == {"pesticide": 31, "red clay": 12, "tacky": 15}, r["planters"]
assert r["buffs"]["mondo blessing"] == 0 and r["buffs"]["bubble bloat"] == 6.0
assert r["nectars"]["invigorating"] == 29
assert parse_report({"title": "[23:01:05] Converting Balloon"}) is None
print("ok", r)

from report_parser import parse_item_report
it = parse_item_report({"title": "Item Report - Pine Tree <:pt:5>", "footer": {"text": "Gather Duration: 8m0s"}, "fields": [
 {"name": "Item", "value": "Blueberry\nSunflower Seed\nRoyal Jelly"},
 {"name": "Gain", "value": "+59\n+8\n+1"},
 {"name": "Total", "value": "86.84K\n80.78K\n9.27M"}]})
assert it["field"] == "Pine Tree" and it["gather_s"] == 480
assert it["items"][1] == {"item": "Sunflower Seed", "gain": 8, "total": 80780.0}, it
assert it["items"][2]["total"] == 9.27e6
it2 = parse_item_report({"title": "Item Report - Pine Tree", "description": "Item Gain Total\nBlueberry +59 86.84K\nRoyal Jelly +1 9.27M"})
assert len(it2["items"]) == 2
print("items ok")

from report_parser import parse_balloon_convert
b = parse_balloon_convert({"title": "[23:01:05] Finished Converting: 00:59", "description": "<:h:1> Balloon Honey: 197.4B"})
assert b == {"seconds": 59, "honey": 197.4e9}, b
assert parse_balloon_convert({"title": "[23:01:05] Converting Balloon"}) is None
print("balloon ok")

from report_parser import parse_event
def ev(t): return parse_event({"title": t})
assert ev("[08:53:10] Travelling To: Submit Polar Bear Quest (Polar Bear)")["kind"] == "polar_submit"
e = ev("[08:52:23] Travelling To: Kill Rhino Beetle in Blue Flower (Polar Bear)")
assert e["kind"] == "travel_polar" and e["field"] == "Blue Flower" and e["polar"]
assert ev("[09:49:56] Travelling To: Pine Tree Field")["kind"] == "travel"
assert ev("[09:50:18] Gathering: Pine Tree")["kind"] == "gather_start"
g = ev("[09:58:09] Gathering Pine Tree: 07:52/10:00"); assert g["kind"] == "gather_progress" and g["field"] == "Pine Tree"
assert ev("[08:52:31] Killing Bug: Rhino Beetle")["kind"] == "kill_start"
assert ev("[08:52:38] Bug Killed: Rhino Beetle")["kind"] == "kill_done"
assert ev("[09:49:07] Resetting Character: Attempt 1")["kind"] == "reset"
assert ev("[09:49:54] Converting Balloon")["kind"] == "converting"
assert ev("[23:30:22] Backpack Full: 100%")["kind"] == "backpack"
assert ev("[23:30:22] Gathering Finished: 07:50")["kind"] == "gather_done"
assert ev("[23:02:20] Buff: Mondo Chick")["kind"] == "buff"
assert parse_event({"title": "Item Report - Pine Tree"}) is None
print("events ok")
