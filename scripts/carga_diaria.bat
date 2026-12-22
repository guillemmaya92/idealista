@echo off
rem Carga diaria de Idealista -> Supabase.
rem Lo lanza el Programador de tareas de Windows (o a mano: scripts\carga_diaria.bat).
rem Por defecto rastrea TODA la provincia de Barcelona con codigo postal.
rem Cambia el comando de abajo si quieres otra provincia/zona (ver `uv run idealista-scraper provincias`).
setlocal
cd /d "%~dp0.."
if not exist logs mkdir logs
echo [%date% %time%] inicio carga diaria >> logs\carga_diaria.log
uv run idealista-scraper scrape --provincia barcelona --all --cp --delay 0.5 --preview 0 >> logs\carga_diaria.log 2>&1
set CODE=%ERRORLEVEL%
echo [%date% %time%] fin (codigo %CODE%) >> logs\carga_diaria.log
exit /b %CODE%
