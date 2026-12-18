# Windows screen reader

Reads your **buff bar** (top-left of Roblox) and the **Honey/Pollen** numbers every 30 minutes
with OCR and sends the numbers to the dashboard on your Pi (Graphs tab, "Buff counts from screen").

- The screenshot is only held in memory and thrown away immediately. No picture files are kept.
- Windows Task Scheduler starts it every 30 min and it exits after ~10 seconds, so nothing uses memory in between
  (about 150 MB for those few seconds).
- It only works while Roblox is visible (not minimised, not covered by another window).

## Setup (once)
1. **Pi first:** in `~/beeswarm-bot/.env` add `AGENT_KEY=` and a long made-up word, then
   `sudo systemctl restart beeswarm-bot`.
2. Install Python 3.10-3.12 from https://www.python.org/downloads/ (tick **Add python.exe to PATH**).
3. Copy this `windows_agent` folder to your PC (e.g. `C:\beeswarm`). Open Command Prompt in it:
   ```
   pip install -r requirements.txt
   python agent.py
   ```
   It creates `config.json` and stops. Open it in Notepad and set `pi_url` (e.g. `http://192.168.1.50:8080`)
   and `key` (the same word as `AGENT_KEY`).
4. Start Roblox, then check where the capture boxes land:
   ```
   python agent.py preview
   ```
   A screenshot opens: **red** box = buff bar, **yellow** lines = icon slots (one icon per slot),
   **green** = Honey and Pollen. Edit `buff_region` `[left, top, width, height]`, `tile_pitch`
   (pixels between icons) and the honey/pollen regions in `config.json` until they line up, and preview again.
5. Teach it your buff icons:
   ```
   python agent.py label
   ```
   Each unknown icon opens as a picture and you type its name (e.g. `Mondo Blessing`); press Enter to skip
   things that are not buffs. Run `label` again whenever a new kind of buff shows up.
6. Test: `python agent.py once` should print the buffs it found and send them.
7. Make it automatic: double-click `install_task.bat`. (Remove later with `schtasks /delete /tn BeeswarmScreenReader /f`.)

## Limits
- Whole numbers (x401, x1000, x31) read well. Decimals such as x5.46 often lose the dot or a digit, so treat those as approximate.
- If the wrong buff names show up, make `match_threshold` smaller (stricter). If real buffs are ignored, make it bigger.
- Different screen size or Roblox window size means different pixel positions: redo `preview`.
