@echo off
chcp 65001 >nul
echo ============================================
echo   Сопоставление участков e-TOLL с картой OSM
echo   Навигатор не меняется, только отчёты
echo ============================================
echo.
if not exist C:\truck-nav\valhalla_data\poland-latest.osm.pbf (
  echo Не найдена карта C:\truck-nav\valhalla_data\poland-latest.osm.pbf. Сообщите об этом Claude.
  pause
  exit /b 1
)
docker info >nul 2>&1
if errorlevel 1 (
  echo Docker Desktop не запущен. Запустите его, подождите 1-2 минуты и запустите этот файл ещё раз.
  pause
  exit /b 1
)
echo [1/3] Скачиваю программу сопоставления в отдельную папку matching_run...
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; Invoke-WebRequest https://github.com/Superbl4856/truck-nav/archive/refs/heads/main.zip -OutFile $env:TEMP\truck-nav-match.zip; Remove-Item $env:TEMP\truck-nav-match,C:\truck-nav\matching_run -Recurse -Force -ErrorAction SilentlyContinue; Expand-Archive $env:TEMP\truck-nav-match.zip $env:TEMP\truck-nav-match; Move-Item $env:TEMP\truck-nav-match\truck-nav-main C:\truck-nav\matching_run" || goto err
echo [2/3] Сопоставляю 1037 участков, это долго. Не закрывайте окно...
docker run --rm -v C:\truck-nav\matching_run:/work -v C:\truck-nav\valhalla_data:/osm:ro -w /work python:3.12-slim sh -c "apt-get update -qq && apt-get install -y -qq libexpat1 libbz2-1.0 zlib1g > /dev/null && pip install -q osmium jsonschema && python official/matching/match_osm.py /osm/poland-latest.osm.pbf && { python official/matching/validate_matching.py || true; }" || goto err
echo [3/3] Сохраняю результаты...
robocopy C:\truck-nav\matching_run\official\matching C:\truck-nav\official\matching osm_matching.json >nul
if errorlevel 8 goto err
robocopy C:\truck-nav\matching_run\official\matching\reports C:\truck-nav\official\matching\reports /E >nul
if errorlevel 8 goto err
powershell -NoProfile -Command "Compress-Archive -Path C:\truck-nav\official\matching\osm_matching.json,C:\truck-nav\official\matching\reports -DestinationPath C:\truck-nav\official_matching_results.zip -Force" || goto err
echo.
echo ============================================
echo   ГОТОВО. Пришлите Claude один файл:
echo   C:\truck-nav\official_matching_results.zip
echo ============================================
explorer /select,C:\truck-nav\official_matching_results.zip
pause
exit /b 0
:err
echo.
echo Что-то пошло не так. Сделайте фото этого окна и пришлите Claude.
pause
exit /b 1
