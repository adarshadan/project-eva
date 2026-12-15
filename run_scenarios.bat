@echo off
REM Eva scenario suite: chess puzzles, 2048, a word game, a grocery cart and a trip taken to the
REM payment page (and STOPPED there: nothing is typed into it, Pay is never pressed), and a
REM Calculator + Notepad job. Local test pages only: no real shop, no sign-in, nothing charged.
REM Uses the real Eva (UI Automation, mouse, keyboard): please do not use the PC meanwhile.
REM Writes eva-scenarios.txt. Options: --only grocery,trip   --driver browser   --headed
cd /d "%~dp0"
if exist venv\Scripts\activate.bat call venv\Scripts\activate.bat
python tools\run_scenarios.py %*
pause
