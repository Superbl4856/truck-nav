@echo off
chcp 65001 >nul
echo ============================================
echo   Обновление Truck Nav на ноутбуке
echo ============================================
echo.
if not exist C:\truck-nav\docker-compose.yml (
  echo Не найдена папка C:\truck-nav. Сообщите об этом Claude.
  pause
  exit /b 1
)
docker info >nul 2>&1
if errorlevel 1 (
  echo Docker Desktop не запущен. Запустите его, подождите 1-2 минуты, пока он включится,
  echo и запустите этот файл ещё раз.
  pause
  exit /b 1
)
cd /d C:\truck-nav
echo [1/4] Скачиваю обновление с GitHub...
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest https://github.com/Superbl4856/truck-nav/archive/refs/heads/main.zip -OutFile $env:TEMP\truck-nav.zip" || goto err
powershell -NoProfile -Command "Remove-Item $env:TEMP\truck-nav-x -Recurse -Force -ErrorAction SilentlyContinue; Expand-Archive $env:TEMP\truck-nav.zip $env:TEMP\truck-nav-x -Force" || goto err
echo [2/4] Копирую новые файлы (ваши данные и карта не трогаются)...
robocopy "%TEMP%\truck-nav-x\truck-nav-main" "C:\truck-nav" /E /XD data valhalla_data map saved .git >nul
if errorlevel 8 goto err
echo [3/4] Готовлю данные о запретных дорогах (несколько минут, не закрывайте окно)...
if exist C:\truck-nav\data\restricted_geo.json (
  if exist C:\truck-nav\data\weigh.json (
    echo Данные уже есть, пропускаю.
  ) else (
    echo Ищу весы на карте, это быстро...
    docker compose run --rm extract-weigh || goto err
  )
) else (
  docker compose run --rm extract || goto err
)
if not exist C:\truck-nav\data\toll_network.json (
  echo Сверяю платные дороги e-TOLL с официальным списком (1037 участков), несколько минут...
  docker compose run --rm extract-sections || goto err
)
echo [4/4] Перезапускаю сервер навигатора...
docker compose up -d --build api || goto err
echo.
echo ============================================
echo   ГОТОВО. Можно закрыть это окно.
echo ============================================
pause
exit /b 0
:err
echo.
echo Что-то пошло не так. Сделайте фото или скриншот этого окна и пришлите Claude.
pause
exit /b 1
