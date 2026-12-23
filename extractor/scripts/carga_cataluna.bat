@echo off
rem Carga de Cataluna en Supabase: Girona, Lleida, Barcelona y Tarragona.
rem
rem Uso:
rem   scripts\carga_cataluna.bat             -> alquiler (por defecto)
rem   scripts\carga_cataluna.bat venta       -> operacion venta
rem
rem Cada provincia: TODAS las paginas (--all, troceando por precio si pasa de 1800),
rem codigo postal por barrio/ciudad (--cp, usa cache) y upsert en public.listings.
rem Log: logs\carga_cataluna.log   (se anade al final, no se sobreescribe)
rem
rem --no-sync: usa el entorno ya instalado sin intentar reconstruirlo (si la web u otro
rem proceso tiene abierto idealista-scraper.exe, uv fallaba con "os error 32").
rem OJO: dentro del bucle for no usar parentesis en los textos de echo; cerrarian el bloque.
setlocal enabledelayedexpansion
cd /d "%~dp0.."
if not exist logs mkdir logs
set LOG=logs\carga_cataluna.log
set OPERACION=%1
if "%OPERACION%"=="" set OPERACION=alquiler
set FALLO=0

echo Carga Cataluna en Supabase - operacion=%OPERACION%
echo Log: %LOG%  (se anade al final)
echo [%date% %time%] ########## inicio Cataluna operacion=%OPERACION% ########## >> %LOG%
for %%P in (Girona Lleida Barcelona Tarragona) do (
    echo --- %%P ...
    echo [%date% %time%] === %%P operacion=%OPERACION% === >> %LOG%
    uv run --no-sync idealista-scraper scrape --provincia %%P --operacion %OPERACION% --all --cp --delay 0.5 --preview 0 >> %LOG% 2>&1
    if errorlevel 1 (
        echo [%date% %time%] === %%P ERROR codigo !ERRORLEVEL! === >> %LOG%
        set FALLO=1
        echo     ERROR en %%P - ver %LOG%
    ) else (
        echo [%date% %time%] === %%P OK === >> %LOG%
        echo     OK
    )
)
if "%FALLO%"=="1" (
    echo [%date% %time%] ########## fin con errores ########## >> %LOG%
    echo Terminado CON ERRORES. Lineas de error del log:
    findstr /C:"ERROR" /C:"error" /C:"Error" %LOG%
) else (
    echo [%date% %time%] ########## fin OK ########## >> %LOG%
    echo Terminado OK. Log completo en %LOG%
)
exit /b %FALLO%
