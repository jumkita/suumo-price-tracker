@echo off
setlocal
cd /d "%~dp0.."
if not exist "data\logs" mkdir "data\logs"
for /f %%I in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd"') do set DAY=%%I
set LOG=data\logs\note_post_%DAY%.log
echo ===== START %DATE% %TIME% =====>> "%LOG%"
git pull --ff-only >> "%LOG%" 2>&1
"C:\Users\jukit\AppData\Local\Programs\Python\Python311\python.exe" scripts\post_note_draft.py >> "%LOG%" 2>&1
set EXITCODE=%ERRORLEVEL%
echo ===== END %DATE% %TIME% exit=%EXITCODE% =====>> "%LOG%"
exit /b %EXITCODE%
