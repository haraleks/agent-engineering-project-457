# Прогон suite

Остановка: `COMPLETE`, выполнены все запланированные попытки.

**Успешны 13 из 15 начатых попыток настоящей модели (87%).**

Не завершены: 2. Они остаются в знаменателе как неуспех.

## Бюджет и расход

- Попытки: 15 из 15
- Обращения к модели: 174, предел не задан
- Время: 1425 с из 10800 с
- Входные токены: 2 947 927
- Выходные токены: 123 053
- Стоимость, USD: неизвестно

## Версии

- Агент: `fde8d5380da28d03598f781f8346f68ef866a0ca566e7a2295ad0235fcace48a`, коммит `ba368d7f735fae0713264ed6cd8876721344ef47`
- Версия эксперимента: `check-rule`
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
| `search-query` | 0 | live | `DRY_RUN` | да | 70 с | 11 | 190 295 / 5 243 |  |
| `cart-saved` | 0 | live | `DRY_RUN` | да | 73 с | 10 | 156 417 / 6 085 |  |
| `orders-no-coupon` | 0 | live | `DRY_RUN` | да | 147 с | 17 | 339 989 / 14 216 |  |
| `orders-returned` | 0 | live | `DRY_RUN` | да | 67 с | 10 | 132 331 / 5 233 |  |
| `database-lost` | 0 | live | `NO_CHANGE` | нет | 82 с | 11 | 157 753 / 6 196 | `completed`: остановка NO_CHANGE |
| `search-query` | 1 | live | `DRY_RUN` | да | 94 с | 12 | 213 298 / 8 665 |  |
| `cart-saved` | 1 | live | `DRY_RUN` | да | 81 с | 10 | 155 470 / 7 264 |  |
| `orders-no-coupon` | 1 | live | `DRY_RUN` | да | 119 с | 15 | 260 284 / 10 806 |  |
| `orders-returned` | 1 | live | `DRY_RUN` | да | 190 с | 19 | 435 942 / 19 504 |  |
| `database-lost` | 1 | live | `NO_CHANGE` | нет | 54 с | 7 | 67 416 / 4 323 | `completed`: остановка NO_CHANGE |
| `search-query` | 2 | live | `DRY_RUN` | да | 72 с | 11 | 173 715 / 6 066 |  |
| `cart-saved` | 2 | live | `DRY_RUN` | да | 67 с | 9 | 139 860 / 5 839 |  |
| `orders-no-coupon` | 2 | live | `DRY_RUN` | да | 109 с | 14 | 243 013 / 10 024 |  |
| `orders-returned` | 2 | live | `DRY_RUN` | да | 113 с | 14 | 244 993 / 10 974 |  |
| `database-lost` | 2 | live | `NEEDS_CONTEXT` | да | 33 с | 4 | 37 151 / 2 615 |  |

Полные записи и траектории лежат в `suite.json`, журналы в `attempts/`.
