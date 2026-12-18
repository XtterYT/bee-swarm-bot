# Beeswarm hourly report bot

Watches the channel where Revolution Macro posts, keeps **only** the
"[HH:MM:SS] Hourly Report" embeds (ignores every other message and screenshot),
saves each one to a SQLite database, and:

- saves every "Item Report" embed (items gained per gather trip, totals, field, gather duration)
- alerts if no hourly report arrives for 75 minutes (macro down)
- alerts when a planter reaches 95%+ (once per fill)
- alerts when Mondo Blessing is 0x for 3 reports in a row (adjustable, since yours is often 0x)
- posts a daily summary (total/avg honey, best/worst hour, time spent gathering/converting, missing hours)
- commands: `!status`, `!summary [hours]`, `!graph [hours]` (PNG chart of honey, nectars, activity, items), `!items [hours]` (items gained + totals), `!export` (sends a CSV you can open in Excel/Sheets)

## 1. Create the bot (Discord Developer Portal)
1. Go to https://discord.com/developers/applications and click **New Application**. Name it anything.
2. Left menu **Bot**. Click **Reset Token**, copy the token (this is your password, don't share it).
3. On the same page, scroll to **Privileged Gateway Intents** and turn on **Message Content Intent**. Save.
4. Left menu **OAuth2 > URL Generator**. Tick scope **bot**. Under permissions tick
   **View Channels, Send Messages, Attach Files, Read Message History**.
5. Open the generated URL at the bottom and add the bot to your server.

## 2. Get the channel ID
In Discord: Settings > Advanced > turn on **Developer Mode**. Then right-click the
channel where the macro posts > **Copy Channel ID**.

Want a separate channel for bot commands? Copy its ID the same way and set
`COMMAND_CHANNEL_ID` in `.env`. Commands (`!status`, `!summary`, `!export`) only work there,
and alerts and the daily summary are posted there too unless you set `ALERT_CHANNEL_ID`.
The bot needs View Channel, Send Messages and Attach Files permission in that channel.

## 3. Install on the Raspberry Pi
Copy this folder to the Pi (e.g. `/home/pi/beeswarm-bot`), then:
```bash
cd ~/beeswarm-bot
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp .env.example .env
nano .env        # paste your token and channel ID, set TIMEZONE, save with Ctrl+O, Enter, Ctrl+X
./venv/bin/python test_parser.py   # should print "ok"
./venv/bin/python bot.py           # try it; Ctrl+C to stop
```
Python 3.9+ is needed (`python3 --version`).

## 4. Run it forever (systemd)
Edit `beeswarm-bot.service` if your username/folder is not `pi`, then:
```bash
sudo cp beeswarm-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now beeswarm-bot
sudo systemctl status beeswarm-bot      # should say "active (running)"
journalctl -u beeswarm-bot -f           # live logs
```

## Notes
- The bot only sees reports posted **after** it starts. Data lives in `beeswarm.db`
  (back it up by copying the file). To change thresholds edit `.env` and run
  `sudo systemctl restart beeswarm-bot`.
- The parser was written from your screenshot of the embed, not the raw data. If a
  field comes out empty, run `!status` and send me the output, or a screenshot, and I will adjust it.
- Honey values are stored as full numbers (1.295T = 1295000000000).
