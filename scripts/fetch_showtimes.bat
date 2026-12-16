@echo off
rem dtryx showtimes - run once a day by Task Scheduler
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
python scripts\fetch_showtimes.py > data\showtimes\_scheduler.txt 2>&1
