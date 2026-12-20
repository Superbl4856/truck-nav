# Truck Nav — маршруты для грузовика по Польше + стоимость e-TOLL

Серверная часть приложения: строит маршрут с учётом **фактического веса, высоты и ширины**
и считает **стоимость платных дорог (e-TOLL)**. Android-приложение будет обращаться к этому API.

## Как это устроено

- **Valhalla** — движок маршрутов (грузовой профиль), карта — OpenStreetMap (Польша).
- **API** (`api/`, FastAPI) — принимает запрос, вызывает Valhalla, находит платные участки
  маршрута и считает стоимость по тарифам из `api/app/tariffs.yaml`.
- **`scripts/extract_toll_ways.py`** — из карты OSM достаёт список дорог, платных для грузовиков.

## Запуск (нужен Docker, ~8 ГБ ОЗУ для первой сборки)

```bash
# 1. Скачать карту Польши (~2 ГБ)
./scripts/download_data.sh

# 2. Запустить Valhalla. Первый старт строит тайлы — это может занять от 10 минут до часа.
docker compose up -d valhalla
docker compose logs -f valhalla      # дождитесь, пока сервер запустится
curl http://localhost:8002/status

# 3. Выделить платные участки из карты
pip install osmium
python scripts/extract_toll_ways.py valhalla_data/poland-latest.osm.pbf data/toll_ways.json

# 4. Запустить API
docker compose up -d --build api
curl http://localhost:8080/health
```

## Пример запроса (Познань → Краков)

```bash
curl -X POST http://localhost:8080/route -H 'Content-Type: application/json' -d '{
  "origin":      {"lat": 52.4064, "lon": 16.9252},
  "destination": {"lat": 50.0647, "lon": 19.9450},
  "vehicle": {"weight_t": 38, "height_m": 3.9, "width_m": 2.55, "length_m": 16.5, "axle_load_t": 11.5},
  "toll":    {"gvw_permitted_t": 40, "euro_class": 6},
  "language": "ru-RU"
}'
```

Ответ: `distance_km`, `duration_min`, `legs[].shape` (polyline, точность 6 знаков), `legs[].maneuvers`
(подсказки), `toll.total` (злотые), `toll.sections` (по участкам), `warnings`.
Документация и тестовая страница: http://localhost:8080/docs

**Два разных веса:** `vehicle.weight_t` — фактический вес рейса (для маршрута: мосты, ограничения),
`toll.gvw_permitted_t` — допустимая полная масса состава из документов (для тарифа e-TOLL).

## Что нужно обновлять и проверять

1. **Тарифы** — в `api/app/tariffs.yaml`. Ставки индексируются каждый январь: добавляйте новый
   период (`valid_from`), сверяя с https://etoll.gov.pl. Ставки для 3,5–12 т на 2027 год взяты из
   вторичного источника — сверьте с официальной таблицей.
2. **Платные участки** — e-TOLL расширяется (с 16.03.2027 планируется ещё около 880 км).
   Обновляйте карту и перезапускайте `extract_toll_ways.py`. Ошибки в данных OSM правятся вручную
   в `data/toll_overrides.json`. Если платных участков получается заметно меньше, чем в официальной
   сети e-TOLL, попробуйте флаг `--assume-motorways-toll` и сверьте результат с калькулятором на etoll.gov.pl.
3. **Платные дороги вне e-TOLL** (частные концессии) пока не учитываются.
4. **Знаки в OSM неполные.** Если на дороге есть знак, а в карте его нет, маршрут может пройти
   через неё. Для критичных трасс сверяйте вручную; позже добавим слой поправок от водителей.

## Тесты

```bash
pip install -r api/requirements.txt pytest osmium
pytest
```
Тесты проверяют расчёт тарифов, разбор тегов OSM и работу API на имитации Valhalla.
**Не проверено на реальной карте Польши** — это нужно сделать при первом запуске.

## Дальше

- Android-приложение (Kotlin + MapLibre): ввод параметров рейса, карта, маршрут, стоимость.
- Офлайн-режим.
