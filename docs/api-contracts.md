# Контракты API по текущему FastAPI-коду

Запуск: `PYTHONPATH=backend uvicorn main:app --app-dir backend --reload`. Интерактивный Swagger: [локальный /docs](http://127.0.0.1:8000/docs); OpenAPI JSON: [локальный /openapi.json](http://127.0.0.1:8000/openapi.json). Адрес доступен **только при запущенном сервере**, это не публичный URL.

| Метод и маршрут | Запрос | Успех (200) | Ошибки |
|---|---|---|---|
| `GET /health` | — | `{"status":"ok","db":"ok"}` или `"down"` | — |
| `POST /api/imports/clients` | multipart с `file` (`.xlsx`) | Отчёт импорта | `422` файл отклонён |
| `POST /api/imports/snapshots` | multipart с `file` (`.xlsx`), `reporting_period` (`2026-Q1` или `I кв. 2026`) и `snapshot_date` (`YYYY-MM-DD`) | Отчёт импорта | `422` файл отклонён, `409` повтор даты среза |
| `GET /api/clients` | — | `{"clients":[...]}`: ID БД, код КЦР, реквизиты, история, `last`, `previous`, `last_closed_stage` (этап последнего закрытого цикла или `null`) | — |
| `GET /api/clients/{client_id}/dynamics` | path: **числовой ID БД**, не `kcr_code` | `client_id`, `kcr_code`, `first_appearance_date`, `history` | `404` клиент не найден |
| `GET /api/clients/{client_id}/calls` | path: ID | история коммуникаций, новые сверху | `404` клиент не найден |
| `GET /api/clients/{client_id}/work` | path: ID | кто ведёт сейчас: `cycle_id`, `operator_id`, `operator_name`, `stage` | `404` клиент не найден |
| `GET /api/work` | — | активные циклы: ответственный, этап, последний звонок | — |
| `GET /api/users` | — | пользователи для входа и выбора ответственного | — |
| `POST /api/clients/{client_id}/take` | path: ID; JSON `{"operator_id": 1, "takeover": false}` | `client_id`, `cycle_id`, `operator_id`, `operator_name`, `stage`, `started_at`, `takeover` | `404` клиент не найден; `409` клиента уже взял другой (без `takeover`); `422` пользователь не найден |
| `POST /api/clients/{client_id}/calls` | path: ID; JSON `operator_id`, `promised_date` (обязателен), `result`, `comment`, `contact_type`, `called_at`, `stage` | `201`: событие звонка | `404` клиент; `409` нет активного цикла или ведёт другой; `422` нет срока/неверный тип или этап |
| `POST /api/clients/{client_id}/summary` | path: ID | нет | `501` заглушка AI |
| `POST /api/clients/search` | — | нет | `501` заглушка AI |

**Звонки без авторизации.** Пока вход не сделан, `operator_id` передаётся в теле запроса. После появления авторизации его нужно брать из токена, а из тела убрать.

**Формат ошибок FastAPI**: `{"detail":"<причина>"}` для ручных `HTTPException`. Автоматическая проверка формы также может вернуть `422` со структурированным массивом `detail`.

## Отчёт импорта

Передайте `preview=true` на любом маршруте, чтобы получить отчёт без записи в БД. Если в книге несколько листов, отчёт вернёт их имена в `sheets`. Передайте выбранное имя как `sheet_name` и повторите предпросмотр. Для сохранения отправьте тот же файл и параметры без `preview`. Сервер повторно проверит данные.

Отчёт содержит `count` (строки данных), `created`, `updated`, `unchanged`, `error_count`, массивы `errors` и `changes`. В срезах `created` — первые наблюдения, а `updated` — новые наблюдения клиентов с предыдущим срезом. Каждая принятая строка среза сохраняется новой записью. `changes` содержит код КЦР, название клиента и либо изменённые поля справочника, либо число непереданных документов в предыдущем и загружаемом срезах. Результат сохранения среза также содержит рассчитанную динамику.

В строках ошибок указаны номер строки в Excel, код КЦР и причина. Например, при неизвестном коде:

```json
{"row":4,"kcr_code":"9999999","reason":"Клиент с таким кодом КЦР не найден"}
```

Предпросмотр возвращает `PREVIEW` или `REJECTED`. Успешное сохранение возвращает `OK` или `PARTIAL` и `batch_id`. Повтор справочника с теми же значениями возвращает `UNCHANGED`. Дубли кода внутри файла, отсутствующий обязательный столбец, отсутствие строк для сохранения при наличии ошибок и повторная дата среза блокируют запись. При отказе во время сохранения отчёт `REJECTED` приходит в поле `detail` ответа `422` или `409`.

## Контракт истории динамики

Пример сокращённого ответа (данные **условные**, поля подтверждены кодом):

```json
{
  "client_id": 1,
  "kcr_code": "1000001",
  "first_appearance_date": "2026-01-20",
  "history": [{
    "snapshot_id": 1,
    "reporting_period": "I кв. 2026",
    "snapshot_date": "2026-01-20",
    "total_documents": 100,
    "missing_documents": 12,
    "missing_percent": 12.0,
    "dynamics_code": "NO_COMPARISON",
    "dynamics_name": "Нет сравнения",
    "is_novice": true,
    "show_novice_badge": true,
    "is_chronic": false,
    "category": "Нет сравнения"
  }]
}
```

`history` отсортирована по дате, при равенстве — по `id`. Коды динамики среза: `NO_COMPARISON`, `ALL_TRANSFERRED`, `FIRST_APPEARED`, `DECREASING`, `FLAT_OR_GROWING`, `REAPPEARED`. Поле `client_types` в списке и истории клиента содержит текущие метки клиента: «VIP», «Новичок» и «Хронический» в любых применимых сочетаниях. В отчёте импорта среза `changes[].client_types` содержит метки на дату загруженного среза. Метка «Новичок» отображается при `show_novice_badge = is_novice AND missing_documents > 0`. Поле `category` оставлено для совместимости. [ADR-0002](adr/0002-model-dannyh-b.md)

В текущем коде для POST импорта и GET динамики **не подключена авторизация по ролям**. Не использовать эту документацию как подтверждение готовности механизма доступа.
