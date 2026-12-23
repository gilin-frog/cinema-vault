@echo off
rem dtryx showtimes - run once a day by Task Scheduler
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
python scripts\fetch_showtimes.py > data\showtimes\_scheduler.txt 2>&1

rem Upload only the showtime files to GitHub, so Obsidian does not need to be open.
rem Other notes are left alone (Obsidian Git still syncs those).
set LOG=data\showtimes\_upload.txt
rem Never wait for a login window: if GitHub login is missing, fail and write it to the log.
set GIT_TERMINAL_PROMPT=0
set GCM_INTERACTIVE=never
set GIT_EDITOR=true
rem If an earlier upload stopped halfway, undo it first (the showtime files stay).
if exist .git\rebase-merge git rebase --abort >> %LOG% 2>&1
if exist .git\rebase-apply git rebase --abort >> %LOG% 2>&1
where git >nul 2>&1 || (echo git not found - Obsidian Git will upload later> %LOG% & goto :eof)
echo %date% %time%> %LOG%
for /l %%i in (1,1,3) do (
  if not exist .git\index.lock goto :upload
  timeout /t 20 /nobreak >nul
)
:upload
git add data/showtimes >> %LOG% 2>&1
git diff --cached --quiet -- data/showtimes && (echo no changes>> %LOG% & goto :eof)
git commit -m "auto: showtimes" -- data/showtimes >> %LOG% 2>&1
git push >> %LOG% 2>&1 && (echo uploaded OK>> %LOG% & goto :eof)
rem GitHub has newer commits. Only pull when no other note has unsaved changes,
rem so Obsidian edits are never stashed and merged by this script.
set DIRTY=
for /f "delims=" %%x in ('git status --porcelain') do set DIRTY=1
if defined DIRTY (echo other notes have changes - not pulling. Use GitHub Desktop: Pull, then Push>> %LOG% & goto :eof)
git pull --rebase >> %LOG% 2>&1 || (git rebase --abort >> %LOG% 2>&1 & echo pull failed - use GitHub Desktop>> %LOG% & goto :eof)
git push >> %LOG% 2>&1 && echo uploaded OK>> %LOG%
