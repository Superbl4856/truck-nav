# Официальная база участков e-TOLL (ITD)

Главный принцип: **ITD определяет, где и какой участок официально платный. OpenStreetMap только помогает найти его на карте.**
Эта папка пока **не подключена** к навигатору Truck Nav (ни `resolve_toll_sections.py`, ни API, ни раскраска её не читают).

```
official/
  itd/
    source/list-of-toll-sections-in-e-toll-from-2026-02-01.pdf   исходный PDF, историческая копия, только чтение
    official_toll_sections.json                                  А. официальные данные (редакции ITD)
    extract_official_sections.py                                 скрипт извлечения PDF -> JSON + отчёты
    manual_review_2026-02-01.json                                решения ручной проверки по PDF (скрипт извлечения их применяет)
    verify_official_toll_sections.py                             независимый контролёр базы (только чтение)
    reports/manual_pdf_check.md                                  отчёт ручной проверки
    reports/*_initial.*                                          первоначальные отчёты до ручной проверки
    reports/verification_report.md                               отчёт проверки полноты и точности
    reports/review_list.csv                                      строки, которые надо проверить вручную
    reports/diff_vs_toll_sections.csv                            расхождения со старым scripts/toll_sections.json
  matching/
    osm_matching.json                                            В. результаты сопоставления с OSM (пока все UNMATCHED)
    osm_matching.schema.json                                     описание полей записи сопоставления
    README.md
```
Б. Географические данные OSM (координаты, ways, relations) в этой папке не хранятся: они берутся из карты и попадают только в `matching/`.

## official_toll_sections.json

```
schema_version            версия структуры файла
editions[]                редакции перечня; новая редакция ITD ДОБАВЛЯЕТСЯ отдельным элементом, старые не перезаписываются
  edition_id              "2026-02-01"
  document_title          название документа как в PDF
  document_date           дата документа (в PDF не указана: null)
  effective_from          дата начала действия (из названия «from 1/02/2026»)
  source.file/sha256/pages   файл PDF, его SHA-256, число страниц
  extraction              чем извлечено
  verification            итоги: sections_total, sections_ok, sections_review, total_length_m, content_sha256
  sections[]
    section_id            "ITD-2026-02-01-0001": внутренний неизменяемый идентификатор (редакция + порядок)
    order                 порядковый номер в официальном перечне (1..N)
    road_category         A / S / G (как в PDF)
    road_number           как в PDF: A1, S8, DK7 ...
    name_as_in_source     название участка как в PDF, строки одной ячейки склеены одним пробелом, без исправлений
    start_point, end_point  название, разделённое по « -- »; null, если разделить надёжно нельзя
    length_m              длина в метрах, как в PDF
    source_page           страница PDF
    source_name_lines     строки названия так, как они стоят в PDF
    verification_status   OK / REVIEW
    verification_notes    причины, почему нужна ручная проверка
```
`content_sha256` — хэш всего списка участков: изменение любого значения задним числом будет видно.

## Как повторить
```
pip install pdfplumber
python official/itd/extract_official_sections.py
```
Одинаковый PDF даёт побайтно одинаковые файлы (в них нет времени запуска).

## Что скрипт НЕ делает
Не исправляет названия и длины. Сомнительное (например, « - - » вместо « -- », когда разделитель разорван переносом строки)
помечается `REVIEW` и попадает в `reports/review_list.csv`. Опечатки PDF сохраняются как есть («ul . Ludowa», «droga powiatową»).
