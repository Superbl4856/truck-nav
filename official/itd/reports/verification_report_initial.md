# Отчёт проверки полноты и точности: официальный перечень e-TOLL от 01.02.2026

Источник: `official/itd/source/list-of-toll-sections-in-e-toll-from-2026-02-01.pdf` (SHA-256 `238a4f6e1209703e1ce54a43fbc7c634135f65b4d99573f1ef0dab9f62911218`), страниц: 33.

## Итоги

- Участков извлечено: **1037**
- Суммарная длина: **5873768** м (5873.768 км)
- По категориям: A: 150 участков / 1411.999 км, G: 337 участков / 1220.848 км, S: 550 участков / 3240.921 км
- Распознано надёжно (OK): 1027; требуют ручной проверки (REVIEW): 10
- Порядок: номера 1..1037 подряд без пропусков: да; страницы идут по неубыванию: да
- Независимый подсчёт через pdftotext: 1037 строк, совпадает

## Сверка с прежним scripts/toll_sections.json (только чтение)

- Записей в toll_sections.json: 1037; суммарная длина 5873768 м
- Расхождений по полям (дорога, категория, начало, конец, длина) при сравнении строка в строку: **24** — см. `diff_vs_toll_sections.csv`

## Строки PDF, не вошедшие в таблицу (заголовки, подписи, примечания)

- стр. 1: List of toll sections in e-TOLL from 1/02/2026.
- стр. 1: Lenght Name of road section Road Road (m) category number
- стр. 33: Road category: A - motorways S - expressways G - trunkroads (national, provincial, county) Source: MF, KAS

## Участки для ручной проверки

- №172 (стр. 5) DK50 Stanisławów (skrzyżowanie z drogą wojewódzką nr 637) - - skrzyżowanie z drogą powiatową nr 4329W: название не делится на начало и конец по « -- » (частей: 1)
- №186 (стр. 6) DK50 Ogrodniki (skrzyżowanie z drogą powiatową nr 4209W) - - Sadowne, ul. Wiejska (skrzyżowanie z drogą powiatową nr 4202W): название не делится на начало и конец по « -- » (частей: 1)
- №189 (стр. 6) DK50 Grębiszew (skrzyżowanie z drogą powiatową nr 2245W) - - Mińsk Mazowiecki, ul. Aureliusza Chróścielewskiego (skrzyżowanie z drogą powiatową nr 2222W): название не делится на начало и конец по « -- » (частей: 1)
- №236 (стр. 8) DK7 Myślenice, ul. Juliusza Słowackiego (skrzyżowanie z drogą wojewódzką nr 967) -- Myślenice, ul. Marszałka Józefa Piłsudskiego (skrzyżowanie z drogą powiatową nr 1977K): строка продолжается на следующей странице: проверить вручную
- №242 (стр. 9) DK7 Głogoczów (skrzyżowanie z drogą powiatową nr 1938K) - - Tarnówka (skrzyżowanie z drogą wojewódzką nr 955): название не делится на начало и конец по « -- » (частей: 1)
- №351 (стр. 13) DK92 Topołowa (skrzyżowanie z drogą powiatową nr 3848W) - - Bramki, ul. Północna (skrzyżowanie z drogą powiatową nr 4115W): название не делится на начало и конец по « -- » (частей: 1)
- №359 (стр. 13) DK92 Nowe Zduny (skrzyżowanie z drogą gminną nr 105421E) - - Łowicz, ul. Zamkowa (skrzyżowanie z drogą krajową nr 14): название не делится на начало и конец по « -- » (частей: 1)
- №365 (стр. 14) DK92 Lutol Suchy (skrzyżowanie z droga powiatową nr 1213F) - - Trzciel, ul. Tadeusza Kościuszki (skrzyżowanie z drogą wojewódzką nr 137): название не делится на начало и конец по « -- » (частей: 1)
- №482 (стр. 19) DK94 Kraczkowa (skrzyżowanie z drogą powiatową nr 1522R) - - Łańcut, ul. Józefa Piłsudskiego: название не делится на начало и конец по « -- » (частей: 1)
- №1012 (стр. 32) S8 Domasław (skrzyżowanie z drogą powiatową nr 1971D) - - Węzeł Kobierzyce: название не делится на начало и конец по « -- » (частей: 1)

Значения автоматически не исправлялись.
