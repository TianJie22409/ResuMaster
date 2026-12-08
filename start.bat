@echo off
REM ============================================================
REM  ResuMaster Web shell - one-click start
REM
REM  IMPORTANT: keep this file ASCII-only with CRLF line endings.
REM  cmd.exe reads .bat files using the system code page, so
REM  Chinese comments or Unix (LF) line endings can break parsing.
REM ============================================================

REM Enter the folder that contains this .bat file
cd /d "%~dp0"

echo.
echo Starting ResuMaster web server at http://127.0.0.1:8001
echo Keep this window OPEN while you use the page. Press Ctrl+C to stop.
echo.

REM Port 8001 because port 8000 is occupied on this machine.
REM If you change WEB_PORT in .env, change the number below too.
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001

echo.
echo [Server stopped] Read the messages above if something went wrong.
pause
