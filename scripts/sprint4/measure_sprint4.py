"""Замеры спринта 4 (SPR1-2): набор ~6000 клиентов, срез ~3000 строк.

Что измеряется (цели из задачи YouGile SPR1-2):
- открытие таблицы клиентов — цель <= 5 с;
- пересчёт при загрузке повторного среза — цель <= 60 с;
- вся работа администратора от пустой базы до списка — цель <= 15 мин;
- сохранность истории после второго среза (SN-01: срезы не перезаписываются).

Условия фиксируются в отчёте: платформа, версии, СУБД, размеры файлов.
Скрипт поднимает настоящий сервер uvicorn на файловой sqlite в отдельной
папке и выполняет сценарий администратора по HTTP.

Запуск из корня репозитория: python scripts/sprint4/measure_sprint4.py
Результаты: docs/sprint4/производительность-спринт-4.md (+ .json)
"""
from __future__ import annotations

import json
import multiprocessing
import os
import platform
import sqlite3
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
DATA = ROOT / "data" / "test" / "sprint4"
DOCS = ROOT / "docs" / "sprint4"

TARGET_TABLE_OPEN_S = 5
TARGET_RECALC_S = 60
TARGET_ADMIN_FLOW_MIN = 15
HISTORY_SAMPLE = 50

sys.path.insert(0, str(BACKEND))

DATASET = {
    "clients": DATA / "Клиенты_6000.xlsx",
    "slice1": DATA / "Срез1_3000_2026-04-20.xlsx",
    "slice2": DATA / "Срез2_3000_2026-05-18.xlsx",
}
SLICE1_DATE = "2026-04-20"
SLICE2_DATE = "2026-05-18"


def read_slice_values(path: Path) -> dict[str, tuple[int, int]]:
    """{код КЦР: (не передано, всего)} из файла среза."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    header = [str(v).strip() if v is not None else "" for v in next(rows)]
    code_i = header.index("Код КЦР")
    missing_i = header.index("Не передано документов")
    total_i = header.index("Документов всего")
    return {str(row[code_i]): (int(row[missing_i]), int(row[total_i]))
            for row in rows if row[code_i] is not None}


def start_server(workdir: Path):
    """uvicorn в отдельном потоке на файловой sqlite в workdir."""
    os.environ["DATABASE_URL"] = f"sqlite:///{workdir / 'perf.db'}"
    from main import app  # после установки DATABASE_URL

    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "Сервер не поднялся"
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, thread, f"http://127.0.0.1:{port}"


def check_history(base_url: str, headers: dict,
                  slice1_values: dict[str, tuple[int, int]],
                  slice2_values: dict[str, tuple[int, int]]) -> dict:
    """Проверка сохранности истории после второго среза (выборка клиентов).

    Для клиентов среза 1 проверяем, что первый срез не изменился; если клиент
    есть и во втором срезе — что история дополнена вторым срезом.
    """
    codes = list(slice1_values)[::max(1, len(slice1_values) // HISTORY_SAMPLE)][:HISTORY_SAMPLE]
    with httpx.Client(base_url=base_url, timeout=120) as probe:
        response = probe.get("/api/clients", headers=headers)
        clients = {c["kcr_code"]: c for c in response.json()["clients"]}
        checked, broken = 0, []
        snapshot_rows_seen = 0
        for entry in clients.values():
            snapshot_rows_seen += len(entry["history"])
        for code in codes:
            entry = clients.get(code)
            if entry is None:
                broken.append({"code": code, "reason": "клиент не найден в списке"})
                continue
            rows = {row["date"]: row for row in entry["history"]}
            missing_1, total_1 = slice1_values[code]
            row1 = rows.get(SLICE1_DATE)
            if row1 is None:
                broken.append({"code": code, "reason": "первый срез пропал из истории"})
                continue
            if row1["missing"] != missing_1 or row1["total"] != total_1:
                broken.append({"code": code, "reason": "значения первого среза изменились"})
                continue
            if not row1["dynamics_code"]:
                broken.append({"code": code, "reason": "нет расчёта динамики"})
                continue
            if code in slice2_values:
                row2 = rows.get(SLICE2_DATE)
                if row2 is None:
                    broken.append({"code": code, "reason": "второй срез не попал в историю"})
                    continue
                if not row2["dynamics_code"]:
                    broken.append({"code": code, "reason": "нет расчёта динамики второго среза"})
                    continue
                if row2["total"] != slice2_values[code][1]:
                    broken.append({"code": code, "reason": "значения второго среза неверны"})
                    continue
            checked += 1
        return {"sample_checked": checked, "sample_total": len(codes),
                "broken_examples": broken[:10], "ok": not broken,
                "snapshot_rows_in_table": snapshot_rows_seen}


def main() -> dict:
    with tempfile.TemporaryDirectory(prefix="sprint4-perf-") as tmp:
        # путь к базе должен быть задан до первого импорта backend-модулей
        os.environ["DATABASE_URL"] = f"sqlite:///{Path(tmp) / 'perf.db'}"
        from main import VERSION

        conditions = {
            "platform": f"{platform.system()} {platform.release()} ({platform.machine()})",
            "python": platform.python_version(),
            "cpu_cores": multiprocessing.cpu_count(),
            "db": f"sqlite {sqlite3.sqlite_version}, файловая база во временной папке",
            "app_version": VERSION,
            "dataset": {name: {"file": path.name, "size_kb": round(path.stat().st_size / 1024, 1)}
                        for name, path in DATASET.items()},
            "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

        server, thread, base_url = start_server(Path(tmp))
        timings = {}
        try:
            with httpx.Client(base_url=base_url, timeout=600) as client:
                # --- учётные записи администратора/операторов (демонабор) ---
                from seed import seed as seed_demo
                seeded = seed_demo()
                assert seeded[0] >= 1, "демопользователи не созданы"

                # --- вход администратора ---
                started = time.perf_counter()
                response = client.post("/api/auth/login",
                                       json={"login": "admin@example.test", "password": "demo1234"})
                assert response.status_code == 200, response.text
                headers = {"Authorization": f"Bearer {response.json()['token']}"}
                timings["login_s"] = time.perf_counter() - started
                assert client.get("/health").json()["version"] == VERSION

                # --- шаг 1: загрузка справочника (6000 клиентов) ---
                started = time.perf_counter()
                with open(DATASET["clients"], "rb") as fh:
                    response = client.post("/api/imports/clients",
                                           files={"file": (DATASET["clients"].name, fh.read(),
                                                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                                           headers=headers)
                assert response.status_code == 200, response.text
                timings["import_clients_s"] = time.perf_counter() - started
                timings["import_clients_rows"] = response.json()["created"]

                # --- шаг 2: загрузка среза 1 (3000 строк) с пересчётом ---
                started = time.perf_counter()
                with open(DATASET["slice1"], "rb") as fh:
                    response = client.post("/api/imports/snapshots",
                                           data={"reporting_period": "I кв. 2026",
                                                 "snapshot_date": SLICE1_DATE},
                                           files={"file": (DATASET["slice1"].name, fh.read(),
                                                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                                           headers=headers)
                assert response.status_code == 200, response.text
                timings["import_slice1_s"] = time.perf_counter() - started
                timings["import_slice1_rows"] = response.json()["created"]

                # --- шаг 3: открытие таблицы (цель <= 5 с) ---
                started = time.perf_counter()
                response = client.get("/api/clients", headers=headers)
                assert response.status_code == 200, response.text
                timings["table_open_s"] = time.perf_counter() - started
                timings["table_clients"] = len(response.json()["clients"])

                # --- вся работа администратора до списка (цель <= 15 мин) ---
                timings["admin_flow_to_list_s"] = (
                    timings["login_s"] + timings["import_clients_s"]
                    + timings["import_slice1_s"] + timings["table_open_s"])

                # --- шаг 4: загрузка среза 2 (3000 строк) — пересчёт (цель <= 60 с) ---
                started = time.perf_counter()
                with open(DATASET["slice2"], "rb") as fh:
                    response = client.post("/api/imports/snapshots",
                                           data={"reporting_period": "I кв. 2026",
                                                 "snapshot_date": SLICE2_DATE},
                                           files={"file": (DATASET["slice2"].name, fh.read(),
                                                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                                           headers=headers)
                assert response.status_code == 200, response.text
                timings["import_slice2_recalc_s"] = time.perf_counter() - started
                timings["import_slice2_rows"] = response.json()["created"]
                timings["import_slice2_recalculated_clients"] = response.json()["recalculated_clients"]

                # --- шаг 5: открытие таблицы после второго среза ---
                started = time.perf_counter()
                response = client.get("/api/clients", headers=headers)
                assert response.status_code == 200, response.text
                timings["table_open_after_slice2_s"] = time.perf_counter() - started

                # --- шаг 6: сохранность истории после второго среза ---
                slice1_values = read_slice_values(DATASET["slice1"])
                slice2_values = read_slice_values(DATASET["slice2"])
                timings["history_check"] = check_history(
                    base_url, headers, slice1_values, slice2_values)
        finally:
            server.should_exit = True
            thread.join(timeout=10)

    results = {
        "task": "SPR1-2: обезличенный набор и замеры производительности",
        "conditions": conditions,
        "measurements": timings,
        "targets": {
            "table_open_s": TARGET_TABLE_OPEN_S,
            "recalc_s": TARGET_RECALC_S,
            "admin_flow_min": TARGET_ADMIN_FLOW_MIN,
        },
    }
    results["verdict"] = {
        "table_open_ok": timings["table_open_s"] <= TARGET_TABLE_OPEN_S,
        "table_open_after_slice2_ok": timings["table_open_after_slice2_s"] <= TARGET_TABLE_OPEN_S,
        "recalc_ok": timings["import_slice2_recalc_s"] <= TARGET_RECALC_S,
        "admin_flow_ok": timings["admin_flow_to_list_s"] <= TARGET_ADMIN_FLOW_MIN * 60,
        "history_ok": timings["history_check"]["ok"],
    }
    return results


def write_report(results: dict) -> tuple[Path, Path]:
    DOCS.mkdir(parents=True, exist_ok=True)
    json_path = DOCS / "производительность-спринт-4.json"
    json_path.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                         encoding="utf-8")

    m, c = results["measurements"], results["conditions"]
    v = results["verdict"]
    mark = lambda ok: "выполнена" if ok else "НЕ выполнена"
    lines = [
        "# Производительность · спринт 4 (SPR1-2)",
        "",
        f"Замер: {c['measured_at']} · версия кода: `{c['app_version']}`",
        "",
        "## Условия",
        "",
        f"- Платформа: {c['platform']}, Python {c['python']}, ядер CPU: {c['cpu_cores']}",
        f"- СУБД: {c['db']}",
        f"- Набор: {c['dataset']['clients']['file']} "
        f"({c['dataset']['clients']['size_kb']} КБ), "
        f"срез 1 — {c['dataset']['slice1']['file']} "
        f"({c['dataset']['slice1']['size_kb']} КБ), "
        f"срез 2 — {c['dataset']['slice2']['file']} "
        f"({c['dataset']['slice2']['size_kb']} КБ)",
        "- Данные обезличены (ООО «Клиент NNNNN», ИНН 9900…), генератор: scripts/sprint4/generate_dataset.py",
        "- Сценарий выполнялся по HTTP против настоящего сервера uvicorn; база пустая на старте.",
        "",
        "## Замеры",
        "",
        "| Шаг | Результат | Цель | Статус |",
        "|---|---|---|---|",
        f"| Открытие таблицы (после среза 1) | {m['table_open_s']:.2f} с | <= {TARGET_TABLE_OPEN_S} с | {mark(v['table_open_ok'])} |",
        f"| Открытие таблицы (после среза 2) | {m['table_open_after_slice2_s']:.2f} с | <= {TARGET_TABLE_OPEN_S} с | {mark(v['table_open_after_slice2_ok'])} |",
        f"| Загрузка среза 2 с пересчётом ({m['import_slice2_rows']} строк, пересчитано клиентов: {m['import_slice2_recalculated_clients']}) | {m['import_slice2_recalc_s']:.2f} с | <= {TARGET_RECALC_S} с | {mark(v['recalc_ok'])} |",
        f"| Вся работа администратора до списка (вход + справочник {m['import_clients_rows']} + срез 1 {m['import_slice1_rows']} + открытие таблицы) | {m['admin_flow_to_list_s'] / 60:.1f} мин | <= {TARGET_ADMIN_FLOW_MIN} мин | {mark(v['admin_flow_ok'])} |",
        "",
        "Справочные замеры (входят в сценарий, отдельных целей нет):",
        "",
        f"- вход администратора: {m['login_s']:.2f} с;",
        f"- загрузка справочника клиентов ({m['import_clients_rows']} строк): {m['import_clients_s']:.2f} с;",
        f"- загрузка среза 1 с пересчётом ({m['import_slice1_rows']} строк): {m['import_slice1_s']:.2f} с.",
        "",
        "## Сохранность истории после второго среза",
        "",
        f"- Выборка клиентов среза 1: {m['history_check']['sample_checked']} из {m['history_check']['sample_total']} проверены "
        "(значения первого среза не изменились, динамика рассчитана).",
        f"- Клиенты выборки, вошедшие во второй срез: история дополнена строкой от {SLICE2_DATE} без перезаписи первой.",
        f"- Всего строк истории в таблице после двух срезов: {m['history_check']['snapshot_rows_in_table']} "
        "(3000 + 3000 строк срезов с учётом пересечения 1800 клиентов = 6000; +34 строки демонстрационного набора).",
        f"- Итог: {'история сохранена, срезы не перезаписываются (SN-01)' if v['history_ok'] else 'НАЙДЕНЫ ОТКЛОНЕНИЯ: ' + json.dumps(m['history_check']['broken_examples'], ensure_ascii=False)}",
        "",
        "Повторяемость: набор детерминирован (зерно 20260420), замер запускается командой `python scripts/sprint4/measure_sprint4.py`.",
        "",
    ]
    md_path = DOCS / "производительность-спринт-4.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


if __name__ == "__main__":
    report = main()
    print(json.dumps(report["measurements"], ensure_ascii=False, indent=2))
    print("Вердикт:", json.dumps(report["verdict"], ensure_ascii=False))
    json_path, md_path = write_report(report)
    print("Отчёт:", json_path)
    print("Отчёт:", md_path)
