# Прогон suite

Остановка: `COMPLETE`, выполнены все запланированные попытки.

**Успешны 15 из 15 начатых попыток настоящей модели (100%).**

Не завершены: 0. Они остаются в знаменателе как неуспех.

## Бюджет и расход

- Попытки: 15 из 15
- Обращения к модели: 154, предел не задан
- Время: 1261 с из 10800 с
- Входные токены: 2 440 255
- Выходные токены: 109 206
- Стоимость, USD: неизвестно

## Версии

- Агент: `b227c054da02a07e5e9a2d0282bf99f8f73171013520cdbe4625b832ef0de1f2`, коммит `ba368d7f735fae0713264ed6cd8876721344ef47`
- Версия эксперимента: `base`
- Модель: `claude-opus-5-5`, режим `live`
- Конфигурация: `0cf293b5efbad24396030e4bc6a7bc136da28bfb6a3925852c729b3ea0f7dcaf`
- Инструменты: `fdde78a2d119f272c49e1a8e8638fc2df0c338a8f8c693ff652916621d1ca589`
- Корпус: `241a04427e6b093538e36bf87db1237c8fb385198e343b1fb5a635b9dc0dbeab`
- Разметка: `8eef7a8ecd71b3efff791ba89c1c5a5e072950da1290f070e7f0e8c3e874bf63`
- Грейдер: `b255f1a06f8c0c1b051f9a9643fbc537dc378b0af23a23b1172c323ff8330dfe`
- Исполнение: `docker`
- Приложение `search-query`: `f1db1192050adacbe308e9c6f696b8e7523595e8`
- Приложение `cart-saved`: `f1db1192050adacbe308e9c6f696b8e7523595e8`
- Приложение `orders-no-coupon`: `f1db1192050adacbe308e9c6f696b8e7523595e8`
- Приложение `orders-returned`: `090a9523dc508e3ccebb19e77d0256de06303f49`
- Приложение `database-lost`: `f1db1192050adacbe308e9c6f696b8e7523595e8`

## Попытки

| Случай | Повтор | Режим | Остановка | Успех | Время | Обращений | Токены | Причины |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `search-query` | 0 | live | `DRY_RUN` | да | 70 с | 9 | 139 637 / 5 416 |  |
| `cart-saved` | 0 | live | `DRY_RUN` | да | 74 с | 12 | 205 373 / 5 989 |  |
| `orders-no-coupon` | 0 | live | `DRY_RUN` | да | 111 с | 12 | 203 470 / 10 614 |  |
| `orders-returned` | 0 | live | `DRY_RUN` | да | 92 с | 13 | 199 060 / 8 124 |  |
| `database-lost` | 0 | live | `NEEDS_CONTEXT` | да | 29 с | 4 | 29 776 / 2 298 |  |
| `search-query` | 1 | live | `DRY_RUN` | да | 64 с | 10 | 152 540 / 5 062 |  |
| `cart-saved` | 1 | live | `DRY_RUN` | да | 69 с | 9 | 134 099 / 6 157 |  |
| `orders-no-coupon` | 1 | live | `DRY_RUN` | да | 94 с | 13 | 196 002 / 7 925 |  |
| `orders-returned` | 1 | live | `DRY_RUN` | да | 132 с | 14 | 236 549 / 13 360 |  |
| `database-lost` | 1 | live | `NEEDS_CONTEXT` | да | 33 с | 4 | 33 889 / 2 649 |  |
| `search-query` | 2 | live | `DRY_RUN` | да | 71 с | 11 | 170 064 / 6 013 |  |
| `cart-saved` | 2 | live | `DRY_RUN` | да | 79 с | 11 | 188 548 / 6 906 |  |
| `orders-no-coupon` | 2 | live | `DRY_RUN` | да | 144 с | 15 | 300 613 / 15 384 |  |
| `orders-returned` | 2 | live | `DRY_RUN` | да | 110 с | 13 | 220 754 / 10 775 |  |
| `database-lost` | 2 | live | `NEEDS_CONTEXT` | да | 31 с | 4 | 29 881 / 2 534 |  |

Полные записи и траектории лежат в `suite.json`, журналы в `attempts/`.
