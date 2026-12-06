"""Генерация обезличенного набора данных для спринта 4 (SPR1-2).

Создаёт в data/test/sprint4/:
- Клиенты_6000.xlsx — справочник из 6000 обезличенных клиентов;
- Срез1_3000_YYYY-ММ-ДД.xlsx — срез отчётного периода I кв. 2026 (~3000 строк);
- Срез2_3000_YYYY-ММ-ДД.xlsx — повторный срез того же периода (~3000 строк,
  частично пересекается со срезом 1) для проверки сохранности истории.

Данные полностью синтетические: названия «ООО «Клиент NNNNN»», ИНН/КПП
из обезличенного диапазона 9900…, контактных данных нет. Набор детерминирован
(фиксированное зерно генератора) — результаты замеров воспроизводимы.

Запуск: python scripts/sprint4/generate_dataset.py [--out data/test/sprint4]
"""
from __future__ import annotations

import argparse
import random
from datetime import date, timedelta
from pathlib import Path

import openpyxl

CLIENTS_COUNT = 6000
SLICE1_COUNT = 3000
SLICE2_COUNT = 3000
SEED = 20260420
SLICE1_DATE = date(2026, 4, 20)
SLICE2_DATE = date(2026, 5, 18)
PERIOD = "I кв. 2026"

CLIENT_HEADERS = ("Код КЦР", "ИНН", "КПП", "Название организации",
                  "Тип клиента", "Дата подключения", "Не включать в работу")
SLICE_HEADERS = ("Код КЦР", "Документов всего", "Не передано документов")


def make_clients() -> list[dict]:
    rng = random.Random(SEED)
    clients = []
    # коды КЦР 200001…206000 — вне демонстрационного набора 1000001…1000020
    for index in range(1, CLIENTS_COUNT + 1):
        clients.append({
            "Код КЦР": str(200000 + index),
            "ИНН": str(rng.randint(9900000000, 9999999999)),
            "КПП": str(rng.randint(990100000, 999999999)),
            "Название организации": f"ООО «Клиент {index:05d}»",
            "Тип клиента": "Юридическое лицо",
            "Дата подключения": date(2020, 1, 1) + timedelta(days=rng.randint(0, 2190)),
            "Не включать в работу": "да" if rng.random() < 0.02 else "",
        })
    return clients


def make_slice(clients: list[dict], codes: set[str], rng: random.Random) -> list[dict]:
    """Срез: у части клиентов документы переданы, у остальных остаток 0..всего."""
    rows = []
    for client in clients:
        if client["Код КЦР"] not in codes:
            continue
        total = rng.randint(5, 120)
        if rng.random() < 0.25:
            missing = 0  # все переданы
        else:
            missing = rng.randint(1, max(1, total // 3))
        rows.append({"Код КЦР": client["Код КЦР"],
                     "Документов всего": total,
                     "Не передано документов": missing})
    return rows


def write_workbook(path: Path, headers: tuple[str, ...], rows: list[dict]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Данные"
    ws.append(list(headers))
    for row in rows:
        ws.append([row.get(header) for header in headers])
    wb.save(path)


def generate(out: Path) -> dict:
    rng = random.Random(SEED)
    clients = make_clients()
    all_codes = [client["Код КЦР"] for client in clients]
    slice1_codes = set(rng.sample(all_codes, SLICE1_COUNT))
    # срез 2: часть клиентов из среза 1 (проверка истории) + новые клиенты,
    # среди новых есть «новички» — первое появление именно в срезе 2
    overlap = round(SLICE2_COUNT * 0.6)
    slice2_codes = set(rng.sample(sorted(slice1_codes), overlap))
    slice2_codes |= set(rng.sample(sorted(set(all_codes) - slice1_codes),
                                   SLICE2_COUNT - overlap))

    slice1 = make_slice(clients, slice1_codes, rng)
    slice2_values = make_slice(clients, slice2_codes, rng)
    # у повторных клиентов периода «всего документов» не меняется (правило spec.md)
    totals = {row["Код КЦР"]: row["Документов всего"] for row in slice1}
    for row in slice2_values:
        code = row["Код КЦР"]
        if code in totals:
            row["Документов всего"] = totals[code]
        row["Не передано документов"] = min(row["Не передано документов"],
                                            row["Документов всего"])

    out.mkdir(parents=True, exist_ok=True)
    clients_path = out / "Клиенты_6000.xlsx"
    slice1_path = out / f"Срез1_{len(slice1)}_{SLICE1_DATE.isoformat()}.xlsx"
    slice2_path = out / f"Срез2_{len(slice2_values)}_{SLICE2_DATE.isoformat()}.xlsx"
    write_workbook(clients_path, CLIENT_HEADERS, clients)
    write_workbook(slice1_path, SLICE_HEADERS, slice1)
    write_workbook(slice2_path, SLICE_HEADERS, slice2_values)

    return {
        "clients_file": clients_path.name,
        "slice1_file": slice1_path.name,
        "slice2_file": slice2_path.name,
        "clients": len(clients),
        "slice1_rows": len(slice1),
        "slice2_rows": len(slice2_values),
        "slice2_overlap_rows": overlap,
        "slice1_date": SLICE1_DATE.isoformat(),
        "slice2_date": SLICE2_DATE.isoformat(),
        "period": PERIOD,
        "seed": SEED,
    }


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="Обезличенный набор для спринта 4")
    parser.add_argument("--out", default=str(root / "data" / "test" / "sprint4"),
                        help="папка выгрузки (по умолчанию data/test/sprint4)")
    args = parser.parse_args()
    info = generate(Path(args.out))
    print("Набор сформирован:")
    for key, value in info.items():
        print(f"  {key}: {value}")
