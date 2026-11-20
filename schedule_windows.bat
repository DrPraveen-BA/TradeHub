@echo off
REM Registers TradeHub jobs in Windows Task Scheduler (run once, as your user).
REM Edit PY and DIR if your paths differ.
set PY=python
set DIR=%~dp0

schtasks /Create /F /TN "TradeHub Premarket" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 08:00 /TR "cmd /c cd /d %DIR% && %PY% run.py premarket"
schtasks /Create /F /TN "TradeHub Opening"   /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 09:21 /TR "cmd /c cd /d %DIR% && %PY% run.py opening"
schtasks /Create /F /TN "TradeHub Watch"     /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 09:14 /TR "cmd /c cd /d %DIR% && %PY% run.py watch"
REM One-tap trading: replace the line above with →  schtasks /Create /F /TN "TradeHub Watch" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 09:14 /TR "cmd /c cd /d %DIR% && %PY% run.py autotrade"
schtasks /Create /F /TN "TradeHub Midday"    /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 12:31 /TR "cmd /c cd /d %DIR% && %PY% run.py premarket --no-open"
schtasks /Create /F /TN "TradeHub Daily"     /SC DAILY /ST 18:45 /TR "cmd /c cd /d %DIR% && %PY% run.py daily"
schtasks /Create /F /TN "TradeHub Backtest"  /SC WEEKLY /D SAT /ST 10:00 /TR "cmd /c cd /d %DIR% && %PY% run.py backtest --no-open"
echo Done. View in Task Scheduler under "TradeHub *".
