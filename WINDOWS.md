# Запуск на Windows (PowerShell)

Нужен Docker Desktop (режим WSL 2). Все команды — в обычном PowerShell.

```powershell
# 1. Скачать проект
cd C:\
curl.exe -L -o truck-nav.zip https://github.com/Superbl4856/truck-nav/archive/refs/heads/main.zip
Expand-Archive truck-nav.zip C:\
Rename-Item C:\truck-nav-main C:\truck-nav
cd C:\truck-nav

# 2. Скачать карту Польши (~2 ГБ, можно докачивать при обрыве повторной командой)
mkdir valhalla_data
curl.exe -L -C - -o valhalla_data\poland-latest.osm.pbf https://download.geofabrik.de/europe/poland-latest.osm.pbf

# 3. Построить маршрутизатор (первый запуск 10-60 минут)
docker compose up -d valhalla
docker compose logs -f valhalla     # Ctrl+C выходит из просмотра, контейнер продолжает работать
curl.exe http://localhost:8002/status

# 4. Выделить платные участки
docker compose run --rm extract

# 5. Запустить API
docker compose up -d --build api
curl.exe http://localhost:8080/health
```

Тестовая страница: http://localhost:8080/docs
Если сборка карты падает из-за нехватки памяти — создайте файл `C:\Users\<имя>\.wslconfig`
со строками `[wsl2]` и `memory=12GB`, затем `wsl --shutdown` и запустите Docker заново.
