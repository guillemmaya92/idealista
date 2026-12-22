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
rem OJO: dentro del bucle for no usar parentesis en los textos de echo; cerrarian el bloque.
setlocal enabledelayedexpansion
cd /d "%~dp0.."
if not exist logs mkdir logs
set OPERACION=%1
if "%OPERACION%"=="" set OPERACION=alquiler
set FALLO=0

echo [%date% %time%] ########## inicio Cataluna operacion=%OPERACION% ########## >> logs\carga_cataluna.log
for %%P in (Girona Lleida Barcelona Tarragona) do (
    echo [%date% %time%] === %%P operacion=%OPERACION% === >> logs\carga_cataluna.log
    uv run idealista-scraper scrape --provincia %%P --operacion %OPERACION% --all --cp --delay 0.5 --preview 0 >> logs\carga_cataluna.log 2>&1
    if errorlevel 1 (
        echo [%date% %time%] === %%P ERROR codigo !ERRORLEVEL! === >> logs\carga_cataluna.log
        set FALLO=1
    ) else (
        echo [%date% %time%] === %%P OK === >> logs\carga_cataluna.log
    )
)
if "%FALLO%"=="1" (
    echo [%date% %time%] ########## fin con errores ########## >> logs\carga_cataluna.log
) else (
    echo [%date% %time%] ########## fin OK ########## >> logs\carga_cataluna.log
)
exit /b %FALLO%
