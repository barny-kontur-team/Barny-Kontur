"""Read Excel rows and keep the original row numbers for validation reports."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO

from openpyxl import load_workbook

CODE = "Код КЦР"
ANON_PREFIX = "ID:"
ANON_HEADERS = {
    "идентификатор", "обезличенный идентификатор", "id клиента",
    "уникальный идентификатор", "уникальный обезличенный идентификатор",
    "уникальны обезличинный идентификатор", "уникальный обезличинный идентификатор",
    "идентификатор клиента", "обезличенный id",
}
TOTAL = "Документов всего"
MISSING = "Не передано документов"
CLIENT_REQUIRED = (CODE, "ИНН", "Название организации")
SNAPSHOT_REQUIRED = (CODE, MISSING)
CLIENT_TEXT_FIELDS = {
    "ИНН": ("inn", 12),
    "КПП": ("kpp", 9),
    "Название организации": ("organization_name", 255),
    "Тип клиента": ("client_type", 50),
}


class ImportValidationError(ValueError):
    def __init__(self, message: str, *, row: int | None = None, sheets: tuple[str, ...] = ()):
        super().__init__(message)
        self.row = row
        self.sheets = sheets


@dataclass
class ImportRow:
    number: int
    code: str
    cells: dict
    errors: list[str] = field(default_factory=list)
    anonymous: bool = False

    def error_detail(self) -> dict:
        return {"row": self.number, "kcr_code": self.code or None, "reason": "; ".join(self.errors)}


def cell_text(value) -> str:
    return "" if value is None else str(value).strip()


def read_workbook(content: bytes, kind: str, sheet_name: str | None = None) -> list[ImportRow]:
    try:
        workbook = load_workbook(BytesIO(content), data_only=True, read_only=True)
    except Exception as exc:
        raise ImportValidationError("Не удалось открыть Excel-файл. Проверьте формат .xlsx.") from exc

    try:
        sheets = tuple(sheet.title for sheet in workbook.worksheets if sheet.sheet_state == "visible")
        if (sheet_name and sheet_name not in sheets) or (not sheet_name and len(sheets) != 1):
            raise ImportValidationError("Выберите лист для импорта.", sheets=sheets)
        sheet = workbook[sheet_name or sheets[0]]
        single_column = sheet.max_column == 1
        sheet.reset_dimensions()
        values = sheet.iter_rows(values_only=True)
        header = [cell_text(cell) for cell in next(values, ())]
        aliases = {"всего документов": TOTAL, "всего не отправлено": MISSING,
                   "всего не отправлено документов": MISSING}
        names = (*CLIENT_REQUIRED, *CLIENT_TEXT_FIELDS, "Дата подключения", "Не включать в работу",
                 TOTAL, MISSING)
        fields = {name.casefold(): name for name in names} | aliases
        normalized = [" ".join(value.casefold().split()) for value in header]
        # Single-column ID lists supplied with an empty first row.
        if kind == "clients" and single_column and not any(normalized):
            normalized = ["идентификатор"]
        anonymous = any(name in ANON_HEADERS for name in normalized)
        if anonymous:
            if CODE.casefold() in normalized or sum(name in ANON_HEADERS for name in normalized) != 1:
                raise ImportValidationError("Оставьте один столбец идентификатора или «Код КЦР».", row=1)
            allowed = {TOTAL, MISSING} if kind == "snapshots" else set()
            extra = {i for i, name in enumerate(normalized)
                     if name not in ANON_HEADERS and fields.get(name) not in allowed}
            fields.update(dict.fromkeys(ANON_HEADERS, CODE))
        header = [fields.get(name, "") for name in normalized]
        indices = {name: index for index, name in enumerate(header) if name}
        if len(indices) != sum(bool(name) for name in header):
            raise ImportValidationError("В шапке повторяются столбцы шаблона.", row=1)
        required = CLIENT_REQUIRED if kind == "clients" else SNAPSHOT_REQUIRED
        if anonymous and kind == "clients":
            required = (CODE,)
        absent = [name for name in required if name not in indices]
        if absent:
            raise ImportValidationError("Отсутствуют обязательные столбцы: " + ", ".join(absent), row=1)

        rows = []
        for number, cells in enumerate(values, start=2):
            if not any(cell_text(cell) for cell in cells):
                continue
            if anonymous and any(cell_text(value) for i, value in enumerate(cells)
                                 if i in extra or i >= len(normalized)):
                raise ImportValidationError("Уберите заполненные дополнительные столбцы "
                                            "из обезличенного файла.", row=number)
            record = {name: cells[index] if index < len(cells) else None for name, index in indices.items()}
            row = ImportRow(number, cell_text(record[CODE]), record)
            if anonymous:
                row.anonymous = True
                if not row.code:
                    row.errors.append("Пустой идентификатор")
                elif len(row.code) > 64 - len(ANON_PREFIX):
                    row.errors.append("Идентификатор должен содержать не более 61 символа")
                else:
                    row.code = ANON_PREFIX + row.code
            elif not row.code:
                row.errors.append("Пустой код КЦР")
            elif len(row.code) > 64:
                row.errors.append("Код КЦР должен содержать не более 64 символов")
            rows.append(row)
        if not rows:
            raise ImportValidationError("Нет строк для импорта.")
        return rows
    except ImportValidationError:
        raise
    except Exception as exc:
        raise ImportValidationError("Не удалось прочитать строки Excel-файла.") from exc
    finally:
        workbook.close()


def flag_duplicates(rows: list[ImportRow]) -> bool:
    counts = Counter(row.code for row in rows if row.code)
    for row in rows:
        if counts[row.code] > 1:
            row.errors.append("Повтор идентификатора" if row.anonymous else "Повтор кода КЦР в одном файле")
    return any(count > 1 for count in counts.values())


def anonymous_values(code: str) -> dict:
    return {"inn": "", "organization_name": f"Клиент {code}"}


def client_values(row: ImportRow) -> dict:
    if row.anonymous:
        return anonymous_values(row.code)
    values = {}
    for column, (attribute, max_length) in CLIENT_TEXT_FIELDS.items():
        value = cell_text(row.cells.get(column))
        if not value and column in CLIENT_REQUIRED:
            row.errors.append(f"Пустое поле «{column}»")
        if len(value) > max_length:
            row.errors.append(f"Поле «{column}» должно содержать не более {max_length} символов")
        if column in row.cells:
            values[attribute] = value or None
    if "Дата подключения" in row.cells:
        value = row.cells["Дата подключения"]
        try:
            if isinstance(value, datetime):
                value = value.date()
            elif not isinstance(value, date):
                value = datetime.fromisoformat(cell_text(value)).date() if cell_text(value) else None
            values["connection_date"] = value
        except ValueError:
            row.errors.append("Некорректная дата в поле «Дата подключения»")
    if "Не включать в работу" in row.cells:
        flag = cell_text(row.cells["Не включать в работу"]).casefold()
        if flag not in {"", "да", "true", "1", "нет", "false", "0"}:
            row.errors.append("Поле «Не включать в работу» должно содержать «Да» или «Нет»")
        values["is_do_not_work"] = flag in {"да", "true", "1"}
    return values


def document_count(row: ImportRow, column: str, *, required: bool) -> int | None:
    value = row.cells.get(column)
    if not cell_text(value):
        if required:
            row.errors.append(f"Пустое поле «{column}»")
        return None
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not 0 <= value <= 2_147_483_647 or int(value) != value):
        row.errors.append(f"Поле «{column}» должно содержать целое неотрицательное число до 2147483647")
        return None
    return int(value)


def snapshot_values(row: ImportRow, *, known: bool, has_total: bool) -> tuple[int | None, int | None]:
    if row.code and not known:
        row.errors.append("Клиент с таким кодом КЦР не найден")
    total = document_count(row, TOTAL, required=not has_total)
    missing = document_count(row, MISSING, required=True)
    if total is not None and missing is not None and missing > total:
        row.errors.append("Непереданных документов больше общего количества")
    return total, missing


def parse_workbook(content: bytes, kind: str, known_codes: set[str] | None = None,
                   allow_missing_total_codes: set[str] | None = None) -> list[dict]:
    """Strict validation for the standalone H-02 checks."""
    rows = read_workbook(content, kind)
    flag_duplicates(rows)
    for row in rows:
        if kind == "clients":
            client_values(row)
        else:
            snapshot_values(row, known=known_codes is None or row.code in known_codes,
                            has_total=row.code in (allow_missing_total_codes or ()))
    errors = [f"Строка {row.number}: {'; '.join(row.errors)}" for row in rows if row.errors]
    if errors:
        raise ImportValidationError("; ".join(errors))
    return [row.cells | {CODE: row.code} for row in rows]
