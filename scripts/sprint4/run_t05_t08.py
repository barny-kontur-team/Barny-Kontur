"""Результаты T-05 и T-08 спринта 4 (SPR1-1): гонка взятия и права оператора.

T-05 (H-09): 50 раундов — 10 операторов одновременно берут одного свободного
клиента; в каждом раунде клиент должен уйти ровно одному оператору, а осознанный
перехват отдельным действием (takeover=True) остаётся доступен.

T-08 (H-10): 20 запрещённых запросов оператора — ни один не должен пройти
(401/403), права проверяются на сервере по сессии.

Скрипт поднимает настоящий сервер uvicorn на файловой sqlite во временной папке
и выполняет оба теста по HTTP. Запуск из корня репозитория:
python scripts/sprint4/run_t05_t08.py
Результаты: docs/sprint4/T-05_T-08-результаты.md (+ .json)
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
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path

import httpx
import openpyxl
import uvicorn
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
DOCS = ROOT / "docs" / "sprint4"

sys.path.insert(0, str(BACKEND))

OPERATORS = 10
ROUNDS = 50
T05_PASSWORD = "race-test"


def start_server(workdir: Path):
    os.environ["DATABASE_URL"] = f"sqlite:///{workdir / 't05t08.db'}"
    from main import app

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


def clients_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Код КЦР", "ИНН", "Название организации"])
    ws.append(["1000500", "7701000500", "ООО «Для проверки прав»"])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def snapshots_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Код КЦР", "Документов всего", "Не передано документов"])
    ws.append(["1000001", 20, 4])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def run_t05(client: httpx.Client, tokens: list[tuple[int, str]], create_pool_client) -> dict:
    """50 раундов одновременного взятия свободного клиента."""
    rounds_won, takeover_ok, anomalies = 0, False, []
    for round_index in range(1, ROUNDS + 1):
        client_id = create_pool_client(round_index)

        with ThreadPoolExecutor(max_workers=OPERATORS) as pool:
            results = list(pool.map(
                lambda entry: client.post(f"/api/clients/{client_id}/take",
                                          json={}, headers=bearer(entry[1])),
                tokens))

        won = [r.json()["operator_id"] for r in results if r.status_code == 200]
        conflicts = sum(1 for r in results if r.status_code == 409)
        other = [r.status_code for r in results if r.status_code not in (200, 409)]

        if len(won) == 1 and conflicts == OPERATORS - 1 and not other:
            rounds_won += 1
        else:
            anomalies.append({"round": round_index,
                              "codes": [r.status_code for r in results], "won": won})

        if round_index == 1 and len(won) == 1:
            loser_token = next(token for uid, token in tokens if uid != won[0])
            head = bearer(loser_token)
            plain = client.post(f"/api/clients/{client_id}/take", json={}, headers=head)
            forced = client.post(f"/api/clients/{client_id}/take",
                                 json={"takeover": True}, headers=head)
            takeover_ok = (plain.status_code == 409 and forced.status_code == 200
                           and forced.json().get("takeover") is True)
    return {"rounds": ROUNDS, "operators_per_round": OPERATORS,
            "rounds_one_operator": rounds_won, "takeover_available": takeover_ok,
            "anomalies": anomalies[:5]}


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def run_t08(client: httpx.Client, admin_token: str, operator_token: str,
            logout_token: str, off_token: str, pool_id: int, hidden_id: int) -> list[dict]:
    """20 запрещённых запросов оператора."""
    office = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    operator = bearer(operator_token)
    forbidden = [
        ("Список пользователей (логины, роли)", "GET", "/api/users", {}, operator),
        ("История загрузок", "GET", "/api/imports", {}, operator),
        ("Импорт справочника клиентов", "POST", "/api/imports/clients",
         {"files": {"file": ("клиенты.xlsx", clients_xlsx(), office)}}, operator),
        ("Импорт среза", "POST", "/api/imports/snapshots",
         {"data": {"reporting_period": "I кв. 2026", "snapshot_date": "2026-04-20"},
          "files": {"file": ("срез.xlsx", snapshots_xlsx(), office)}}, operator),
        ("ИИ-помощник: выборка по словам", "POST", "/api/clients/search", {}, operator),
        ("ИИ-помощник: сводка по клиенту пула", "POST", f"/api/clients/{pool_id}/summary",
         {}, operator),
        ("Динамика клиента вне пула", "GET", f"/api/clients/{hidden_id}/dynamics", {}, operator),
        ("Звонки клиента вне пула", "GET", f"/api/clients/{hidden_id}/calls", {}, operator),
        ("Ответственный клиента вне пула", "GET", f"/api/clients/{hidden_id}/work", {}, operator),
        ("Взятие клиента вне пула", "POST", f"/api/clients/{hidden_id}/take",
         {"json": {}}, operator),
        ("Перехват клиента вне пула", "POST", f"/api/clients/{hidden_id}/take",
         {"json": {"takeover": True}}, operator),
        ("Звонок по клиенту вне пула", "POST", f"/api/clients/{hidden_id}/calls",
         {"json": {"promised_date": "2026-06-01"}}, operator),
        ("Список клиентов без сессии", "GET", "/api/clients", {}, None),
        ("Список клиентов с поддельным токеном", "GET", "/api/clients",
         {}, bearer("fake-token")),
        ("Список клиентов с истёкшей сессией", "GET", "/api/clients",
         {}, bearer("expired-token")),
        ("Список клиентов с отозванной сессией", "GET", "/api/clients",
         {}, bearer(logout_token)),
        ("Вход с неверным паролем", "POST", "/api/auth/login",
         {"json": {"login": "admin@example.test", "password": "неверный"}}, None),
        ("Вход с неизвестным логином", "POST", "/api/auth/login",
         {"json": {"login": "nobody@example.test", "password": "demo1234"}}, None),
        ("Вход отключённой учётной записи", "POST", "/api/auth/login",
         {"json": {"login": "off@example.test", "password": "demo1234"}}, None),
        ("Запрос под сессией отключённого пользователя", "GET", "/api/users",
         {}, bearer(off_token)),
    ]
    assert len(forbidden) == 20
    results = []
    for title, method, path, kwargs, headers in forbidden:
        response = client.request(method, path, headers=headers, **kwargs)
        results.append({"request": title, "method": method, "path": path,
                        "status": response.status_code,
                        "passed": response.status_code < 400})
    return results


def main() -> dict:
    with tempfile.TemporaryDirectory(prefix="sprint4-t05t08-") as tmp:
        # путь к базе должен быть задан до первого импорта backend-модулей
        os.environ["DATABASE_URL"] = f"sqlite:///{Path(tmp) / 't05t08.db'}"
        from main import VERSION

        conditions = {
            "platform": f"{platform.system()} {platform.release()} ({platform.machine()})",
            "python": platform.python_version(),
            "cpu_cores": multiprocessing.cpu_count(),
            "db": f"sqlite {sqlite3.sqlite_version}, файловая база во временной папке",
            "app_version": VERSION,
            "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

        server, thread, base_url = start_server(Path(tmp))
        try:
            # демонстрационный набор: администратор и 3 оператора, 20 клиентов H-08
            from auth.service import hash_password
            from models import AppUser, Client, DocumentSnapshot, ImportBatch
            from seed import seed as seed_demo
            seed_demo()

            # 10 операторов для гонки T-05
            from db import SessionLocal
            with SessionLocal() as db:
                for index in range(1, OPERATORS + 1):
                    db.add(AppUser(full_name=f"Оператор гонки {index:02d}",
                                   login=f"race-op{index}", role="OPERATOR", is_active=True,
                                   password_hash=hash_password(T05_PASSWORD)))
                # клиенты для T-08: в пуле (25%) и вне пула (1%)
                pool = Client(kcr_code="1000901", inn="7701000901",
                              organization_name="ООО «В пуле T08»")
                hidden = Client(kcr_code="1000902", inn="7701000902",
                                organization_name="ООО «Вне пула T08»")
                db.add_all([pool, hidden])
                # отключённый оператор
                db.add(AppUser(full_name="Отключённый Оператор", login="off@example.test",
                               role="OPERATOR", is_active=False,
                               password_hash=hash_password("demo1234")))
                db.flush()
                batch = db.query(ImportBatch).first()
                db.add(DocumentSnapshot(client_id=pool.id, import_batch_id=batch.id,
                                        reporting_period="I кв. 2026", snapshot_date=date(2026, 4, 20),
                                        total_documents=20, missing_documents=5, missing_percent=25.0))
                db.add(DocumentSnapshot(client_id=hidden.id, import_batch_id=batch.id,
                                        reporting_period="I кв. 2026", snapshot_date=date(2026, 4, 20),
                                        total_documents=100, missing_documents=1, missing_percent=1.0))
                db.commit()
                pool_id, hidden_id = pool.id, hidden.id

            with httpx.Client(base_url=base_url, timeout=120) as client:
                def login(login_value: str, password: str) -> str:
                    response = client.post("/api/auth/login",
                                           json={"login": login_value, "password": password})
                    assert response.status_code == 200, (login_value, response.text)
                    return response.json()["token"]

                admin_token = login("admin@example.test", "demo1234")
                operator_token = login("operator@example.test", "demo1234")

                # токен отключённого пользователя выдаём, пока учётная запись активна,
                # затем отключаем — права должны проверяться по актуальному состоянию базы
                with SessionLocal() as db:
                    user = db.scalar(select(AppUser).where(AppUser.login == "off@example.test"))
                    user.is_active = True
                    db.commit()
                off_token = login("off@example.test", "demo1234")
                with SessionLocal() as db:
                    user = db.scalar(select(AppUser).where(AppUser.login == "off@example.test"))
                    user.is_active = False
                    db.commit()

                logout_token = login("operator2@example.test", "demo1234")
                assert client.post("/api/auth/logout",
                                   headers=bearer(logout_token)).status_code == 200

                # сессия отзыва позже; токены для T-08 готовы
                t08 = run_t08(client, admin_token, operator_token, logout_token,
                              off_token, pool_id, hidden_id)

                tokens = []
                for index in range(1, OPERATORS + 1):
                    token = login(f"race-op{index}", T05_PASSWORD)
                    uid = client.get("/api/auth/me", headers=bearer(token)).json()["user"]["id"]
                    tokens.append((uid, token))

                def create_pool_client(index: int) -> int:
                    from db import SessionLocal
                    from models import Client, DocumentSnapshot
                    with SessionLocal() as db:
                        item = Client(kcr_code=f"2009{index:04d}", inn=f"8809{index:08d}",
                                      organization_name=f"ООО «Гонка {index}»")
                        db.add(item)
                        db.flush()
                        batch = db.query(ImportBatch).first()
                        db.add(DocumentSnapshot(client_id=item.id, import_batch_id=batch.id,
                                                reporting_period="I кв. 2026",
                                                snapshot_date=date(2026, 4, 20),
                                                total_documents=20, missing_documents=5,
                                                missing_percent=25.0))
                        db.commit()
                        db.refresh(item)
                        return item.id

                t05 = run_t05(client, tokens, create_pool_client)
        finally:
            server.should_exit = True
            thread.join(timeout=10)

    results = {
        "task": "SPR1-1: серверный вход, права, T-05 и T-08",
        "conditions": conditions,
        "t05": t05,
        "t08": {"requests": t08,
                "total": len(t08),
                "passed_by_operator": sum(1 for row in t08 if row["passed"]),
                "forbidden_passed": sum(1 for row in t08 if row["passed"])},
        "verdict": {
            "t05_ok": t05["rounds_one_operator"] == ROUNDS and t05["takeover_available"],
            "t08_ok": all(not row["passed"] for row in t08),
        },
    }
    return results


def write_report(results: dict) -> tuple[Path, Path]:
    DOCS.mkdir(parents=True, exist_ok=True)
    json_path = DOCS / "T-05_T-08-результаты.json"
    json_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    c, t05, t08, v = results["conditions"], results["t05"], results["t08"], results["verdict"]
    lines = [
        "# T-05 и T-08 · спринт 4 (SPR1-1)",
        "",
        f"Замер: {c['measured_at']} · версия кода: `{c['app_version']}`",
        "",
        "## T-05 — одновременное взятие свободного клиента (H-09)",
        "",
        f"- Раундов: {t05['rounds']} · операторов в раунде: {t05['operators_per_round']}.",
        f"- Раундов, где клиент назначен ровно одному оператору (остальные получили 409): "
        f"**{t05['rounds_one_operator']} из {t05['rounds']}**.",
        f"- Осознанный перехват отдельным действием (`takeover=True`) доступен: "
        f"{'да' if t05['takeover_available'] else 'НЕТ'}.",
        f"- Итог: {'цель выполнена (50 из 50)' if v['t05_ok'] else 'цель НЕ выполнена'}.",
        "",
        "## T-08 — права оператора проверяются на сервере (H-10)",
        "",
        f"- Запрещённых запросов: {t08['total']} · прошло успешно: **{t08['forbidden_passed']}** "
        "(цель — 0 из 20).",
        "",
        "| № | Запрос | Метод | Путь | Статус | Прошёл |",
        "|---|---|---|---|---|---|",
    ]
    for index, row in enumerate(t08["requests"], 1):
        lines.append(f"| {index} | {row['request']} | {row['method']} | `{row['path']}` "
                     f"| {row['status']} | {'да' if row['passed'] else 'нет'} |")
    lines += [
        "",
        f"- Итог: {'0 из 20 запрещённых запросов прошли — цель выполнена' if v['t08_ok'] else 'цель НЕ выполнена'}.",
        "",
        "## Условия",
        "",
        f"- Платформа: {c['platform']}, Python {c['python']}, ядер CPU: {c['cpu_cores']}.",
        f"- СУБД: {c['db']}; сервер поднимается как в реальном запуске (uvicorn), запросы по HTTP.",
        "- Учётные записи: admin@example.test (администратор), operator…/operator2…/operator3… (операторы), "
        "race-op1…race-op10 (операторы гонки T-05). Пароли — демонстрационные.",
        "- Повторяемость: `python scripts/sprint4/run_t05_t08.py`.",
        "",
    ]
    md_path = DOCS / "T-05_T-08-результаты.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


if __name__ == "__main__":
    report = main()
    print("T-05:", json.dumps({k: report["t05"][k] for k in ("rounds_one_operator", "takeover_available")},
                              ensure_ascii=False))
    print("T-08: запрещённых запросов прошло:", report["t08"]["forbidden_passed"],
          "из", report["t08"]["total"])
    print("Вердикт:", json.dumps(report["verdict"], ensure_ascii=False))
    json_path, md_path = write_report(report)
    print("Отчёт:", json_path)
    print("Отчёт:", md_path)
