# Скрипты спринта 4 (YouGile SPR1-1, SPR1-2)

Запускать из корня репозитория. Каждый скрипт сам поднимает сервер (uvicorn)
на временной файловой sqlite — рабочий сервер и база не затрагиваются.

| Скрипт | Что делает | Результат |
|---|---|---|
| `generate_dataset.py` | Генерирует обезличенный набор: 6000 клиентов + два среза по 3000 строк (пересечение 1800 клиентов), детерминированный (зерно 20260420) | `data/test/sprint4/*.xlsx` |
| `measure_sprint4.py` | Загружает набор администратором и измеряет: открытие таблицы (цель ≤5 с), пересчёт при втором срезе (≤60 с), всю работу администратора до списка (≤15 мин); проверяет сохранность истории после второго среза | `docs/sprint4/производительность-спринт-4.md` + `.json` |
| `run_t05_t08.py` | Выполняет T-05 (50 раундов × 10 операторов одновременного взятия) и T-08 (20 запрещённых запросов оператора) на настоящем сервере | `docs/sprint4/T-05_T-08-результаты.md` + `.json` |

Тот же функционал покрыт автотестами `backend/tests/test_t05_race.py`,
`backend/tests/test_t08_forbidden.py`, `backend/tests/test_auth.py` —
`cd backend && python -m pytest tests/`.

## Воспроизведение

```bash
python scripts/sprint4/generate_dataset.py
python scripts/sprint4/measure_sprint4.py
python scripts/sprint4/run_t05_t08.py
```

Требования: Python 3.12+, `pip install -r backend/requirements.txt httpx`.
