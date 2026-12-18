@echo off
REM Makes Windows run the screen reader every 30 minutes (only while you are logged in).
REM Nothing stays in memory between runs.
for /f "delims=" %%i in ('where pythonw') do (set PYW=%%i& goto found)
echo Could not find pythonw. Is Python installed and added to PATH?
pause
exit /b 1
:found
schtasks /create /f /sc minute /mo 30 /tn "BeeswarmScreenReader" /tr "\"%PYW%\" \"%~dp0agent.py\" once"
echo.
echo Done. To remove it later: schtasks /delete /tn BeeswarmScreenReader /f
pause
