@echo off
REM ============================================================
REM  ResuMaster Web shell - run all tests
REM
REM  IMPORTANT: keep this file ASCII-only with CRLF line endings.
REM  cmd.exe reads .bat files using the system code page, so
REM  Chinese comments or Unix (LF) line endings can break parsing.
REM ============================================================

cd /d "%~dp0"

echo.
echo Running shell tests: fake model, temp database, real data is NOT touched.
echo.

uv run pytest tests -v

echo.
echo [Tests finished] Read the messages above.
pause
