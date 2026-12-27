@echo off
chcp 65001 >nul
echo ============================================
echo   Карта платных участков e-TOLL
echo ============================================
echo.
if not exist C:\truck-nav\docker-compose.yml (
  echo Не найдена папка C:\truck-nav. Сообщите об этом Claude.
  pause
  exit /b 1
)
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
cd /d C:\truck-nav
echo [1/5] Скачиваю обновление с GitHub...
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; Invoke-WebRequest https://github.com/Superbl4856/truck-nav/archive/refs/heads/main.zip -OutFile $env:TEMP\truck-nav-map.zip; Remove-Item $env:TEMP\truck-nav-map -Recurse -Force -ErrorAction SilentlyContinue; Expand-Archive $env:TEMP\truck-nav-map.zip $env:TEMP\truck-nav-map -Force" || goto err
robocopy "%TEMP%\truck-nav-map\truck-nav-main" "C:\truck-nav" /E /XD data valhalla_data map saved .git matching_run /XF osm_matching.json show_etoll_map.bat >nul
if errorlevel 8 goto err
echo [2/5] Сопоставляю участки с картой и собираю данные.
echo       Первый раз это долго, не закрывайте окно...
docker run --rm -v C:\truck-nav:/work -w /work python:3.12-slim sh -c "apt-get update -qq && apt-get install -y -qq libexpat1 libbz2-1.0 zlib1g > /dev/null && pip install -q osmium jsonschema && python official/matching/run_map.py valhalla_data/poland-latest.osm.pbf" || goto err
echo [3/5] Перезапускаю сервер навигатора...
docker compose up -d --build --force-recreate api || goto err
docker compose up -d || goto err
echo [4/5] Проверяю шесть контрольных маршрутов...
if exist C:\truck-nav\route_results rmdir /s /q C:\truck-nav\route_results
mkdir C:\truck-nav\route_results
docker run --rm -v C:\truck-nav:/work -w /work python:3.12-slim sh -c "pip install -q httpx && python scripts/route_tests.py http://host.docker.internal:8002 http://host.docker.internal:8080 route_results"
if errorlevel 1 echo Проверка маршрутов не прошла до конца. Сделайте фото этого окна для Claude.
powershell -NoProfile -Command "Compress-Archive -Path C:\truck-nav\official\matching\osm_matching.json,C:\truck-nav\official\matching\reports,C:\truck-nav\data\etoll_map,C:\truck-nav\route_results -DestinationPath C:\truck-nav\etoll_map_results.zip -Force" || goto err
echo [5/5] Открываю карту...
timeout /t 3 /nobreak >nul
start http://localhost:8080/etoll
echo.
echo ============================================
echo   ГОТОВО. Карта: http://localhost:8080/etoll
echo   Если страница не открылась, обновите её через минуту.
echo   Результаты для Claude: C:\truck-nav\etoll_map_results.zip
echo ============================================
pause
exit /b 0
:err
echo.
echo Что-то пошло не так. Сделайте фото этого окна и пришлите Claude.
pause
exit /b 1
