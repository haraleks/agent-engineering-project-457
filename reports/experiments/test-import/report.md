# Прогон suite

Остановка: `COMPLETE`, выполнены все запланированные попытки.

**Успешны 14 из 15 начатых попыток настоящей модели (93%).**

Не завершены: 1. Они остаются в знаменателе как неуспех.

## Бюджет и расход

- Попытки: 15 из 15
- Обращения к модели: 137, предел не задан
- Время: 987 с из 10800 с
- Входные токены: 1 887 686
- Выходные токены: 83 884
- Стоимость, USD: неизвестно

## Версии

- Агент: `9f31c44fc33929191b3a758e5e09cf6018b53c7e8648317e4dc878d7b2febd86`, коммит `ba368d7f735fae0713264ed6cd8876721344ef47`
- Версия эксперимента: `test-import`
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
| `search-query` | 0 | live | `DRY_RUN` | да | 62 с | 10 | 161 563 / 4 839 |  |
| `cart-saved` | 0 | live | `DRY_RUN` | да | 72 с | 10 | 149 819 / 6 884 |  |
| `orders-no-coupon` | 0 | live | `DRY_RUN` | да | 62 с | 9 | 113 625 / 5 504 |  |
| `orders-returned` | 0 | live | `DRY_RUN` | да | 74 с | 11 | 149 475 / 7 060 |  |
| `database-lost` | 0 | live | `NEEDS_CONTEXT` | да | 40 с | 5 | 42 064 / 3 376 |  |
| `search-query` | 1 | live | `DRY_RUN` | да | 57 с | 9 | 133 239 / 4 809 |  |
| `cart-saved` | 1 | live | `DRY_RUN` | да | 61 с | 9 | 134 186 / 5 729 |  |
| `orders-no-coupon` | 1 | live | `DRY_RUN` | да | 68 с | 11 | 143 927 / 6 504 |  |
| `orders-returned` | 1 | live | `DRY_RUN` | да | 63 с | 10 | 126 139 / 5 541 |  |
| `database-lost` | 1 | live | `NO_CHANGE` | нет | 63 с | 10 | 128 731 / 5 285 | `completed`: остановка NO_CHANGE |
| `search-query` | 2 | live | `DRY_RUN` | да | 82 с | 11 | 183 050 / 8 066 |  |
| `cart-saved` | 2 | live | `DRY_RUN` | да | 67 с | 9 | 139 910 / 6 042 |  |
| `orders-no-coupon` | 2 | live | `DRY_RUN` | да | 58 с | 9 | 113 527 / 5 475 |  |
| `orders-returned` | 2 | live | `DRY_RUN` | да | 65 с | 10 | 134 646 / 5 668 |  |
| `database-lost` | 2 | live | `NEEDS_CONTEXT` | да | 38 с | 4 | 33 785 / 3 102 |  |

Полные записи и траектории лежат в `suite.json`, журналы в `attempts/`.
