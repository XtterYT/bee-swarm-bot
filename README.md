# Beeswarm dashboard

A small program that runs on your Raspberry Pi. It does two things:

1. **Collects data.** It sits in your Discord server, quietly reads the Revolution Macro
   messages (Hourly Report, Item Report, and "Finished Converting ... Balloon Honey"), and saves
   them in a database file (`beeswarm.db`).
2. **Serves a website** with three tabs: **Overview**, **My Analytics** and **Graphs**.

Everything Discord shows is all the data it can get. Things only on the Revolution website
(planters harvested by field, kills, token counts, honey/sec, pollen graph) are not in the
Discord messages, so they are not on this dashboard.

## 1. Create the bot (Discord Developer Portal)
1. Go to https://discord.com/developers/applications and click **New Application**.
2. Left menu **Bot**. Click **Reset Token** and copy the token (it's a password; never share it or paste it in chats).
3. On the same page turn on **Message Content Intent** under *Privileged Gateway Intents*. Save.
4. **OAuth2 > URL Generator**: tick **bot**, and the permissions **View Channels** and **Read Message History**.
5. Open the generated link and add the bot to your server (skip if already done).

## 2. Get the channel ID
Discord: Settings > Advanced > turn on **Developer Mode**. Right-click the channel the macro posts in > **Copy Channel ID**.

## 3. Install on the Raspberry Pi
Connect to the Pi (SSH or its own terminal), then:
```bash
cd ~
git clone https://github.com/XtterYT/bee-swarm-bot beeswarm-bot
cd beeswarm-bot
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp .env.example .env
nano .env     # paste DISCORD_TOKEN and WATCH_CHANNEL_ID, set TIMEZONE. Save: Ctrl+O, Enter, Ctrl+X
./venv/bin/python test_parser.py     # should end with "balloon ok"
./venv/bin/python bot.py             # test run. Ctrl+C to stop
```

## 4. Open the website
Find the Pi's address:
```bash
hostname -I
```
It prints something like `192.168.1.50`. On any phone or computer **on the same Wi-Fi/network**, open
`http://192.168.1.50:8080` (use your own address). You can also try `http://raspberrypi.local:8080`
(use the Pi's hostname).

The site is empty until the macro posts its first Hourly Report; it only sees messages posted after the bot starts.

## 5. Keep it running 24/7 (systemd)
```bash
sudo cp beeswarm-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now beeswarm-bot
sudo systemctl status beeswarm-bot     # should say "active (running)"
journalctl -u beeswarm-bot -f          # live log (Ctrl+C to leave)
```
The service file assumes user `rpi` and the folder `/home/rpi/beeswarm-bot`. Edit it if yours differ.
It starts automatically when the Pi boots and restarts if it crashes.

## Optional: read buffs from your screen
`windows_agent/` is a small tool for the Windows PC that runs Roblox. It reads the buff counts (x401 and so on) from
the buff bar every 30 minutes and adds them to the Graphs tab. Set `AGENT_KEY` in `.env` first. Steps: `windows_agent/README.md`.

## Updating later
```bash
cd ~/beeswarm-bot && git pull && ./venv/bin/pip install -r requirements.txt && sudo systemctl restart beeswarm-bot
```

## Start-up backfill
When the bot starts it reads the last 24 hours of the channel (needs the **Read Message History** permission) so the site fills in right away. Watch it with `journalctl -u beeswarm-bot -f` ("Backfill finished").

## Rolling 24 hours
Only the last **24 hours** of data is kept. Every hour anything older is deleted, so every number
on the site (including "totals") covers the last 24 hours only. Set `ROLLING_HOURS=0` in `.env` to keep everything.

## Safety / access
- The site is meant for your **home network only**. Don't forward port 8080 on your router.
  To see it away from home, install Tailscale on the Pi and your phone (free, https://tailscale.com).
- To require a password, set `DASHBOARD_PASSWORD=...` in `.env` and restart. (It is basic
  password protection, fine for a home network.)
- Backup = copy `beeswarm.db`. Never commit or share `.env`.

## Optional: Discord replies
By default the bot says nothing in Discord. Set `BOT_REPLIES=true` in `.env` for alerts (macro down
75 min, planter 95%+, Mondo 0x streak), a daily summary, and the commands `!status`, `!summary`,
`!items`, `!graph`, `!export` (these work in `COMMAND_CHANNEL_ID`).

## What each page shows
- **Overview**: total honey, time macroed (estimated: 1h per hourly report), sessions (a new one
  starts when the session timer resets), balloons, honey/hour, macro status (running if a report arrived in the last 75 min), latest nectars/planters/buffs.
- **My Analytics**: the same totals for All time / 24h / 7d / 30d, activity split, average nectar levels, items and fruits gained, trips per field, buff averages.
- **Live activity / Polar Bear quests**: every macro status line (travelling, gathering, killing bugs, resets, converting...) is saved. "Travelling To: Submit Polar Bear Quest" counts as a quest submitted. Time between events is attributed to what you were doing (gathering, polar bear quest, converting, travelling, killing bugs).
- **Graphs**: hourly honey (page back through time), activity minutes, nectar levels, buffs over time, items per day, and the macro's own chart image.
