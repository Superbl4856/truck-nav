@echo off
chcp 65001 >nul
echo ============================================
echo   Диагностика платных дорог e-TOLL
echo   Ничего не меняет, только пишет отчёт
echo ============================================
echo.
if not exist C:\truck-nav\docker-compose.yml (
  echo Не найдена папка C:\truck-nav. Сообщите об этом Claude.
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
if not exist valhalla_data\poland-latest.osm.pbf (
  echo Не найдена карта valhalla_data\poland-latest.osm.pbf. Сообщите об этом Claude.
  pause
  exit /b 1
)
echo [1/2] Скачиваю диагностический скрипт, один новый файл...
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest https://raw.githubusercontent.com/Superbl4856/truck-nav/main/scripts/diagnose_toll_sections.py -OutFile C:\truck-nav\scripts\diagnose_toll_sections.py" || goto err
echo [2/2] Сверяю официальный список с картой, 3-6 минут, не закрывайте окно...
docker compose run --rm extract-sections sh -c "apt-get update -qq && apt-get install -y -qq libexpat1 libbz2-1.0 zlib1g > /dev/null && pip install -q osmium && python scripts/diagnose_toll_sections.py valhalla_data/poland-latest.osm.pbf scripts/toll_sections.json data" || goto err
echo.
echo ============================================
echo   ГОТОВО. Отчёт лежит в папке C:\truck-nav\data
echo   Пришлите Claude файл toll_diagnostics.txt
echo ============================================
explorer C:\truck-nav\data
pause
exit /b 0
:err
echo.
echo Что-то пошло не так. Сделайте фото этого окна и пришлите Claude.
pause
exit /b 1
