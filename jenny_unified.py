#!/usr/bin/env python3
"""
Единый скрипт JENNY (Этап 1: Получение номеров).

Этот файл объединяет логику из components/interface.py, components/numbers.py
и компонентов из components/pairs.py для получения номеров через API.

Зависимости:
    pip install rich
"""

from __future__ import annotations

import base64
import getpass
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

from rich.console import Console
from rich.markup import escape
from rich.table import Table
from rich.panel import Panel
from rich.align import Align
from rich import box

from components.service_scripts import ask_service, run_service_scripts
from components.sms import SmsSession

# --- Конфигурация и Константы ---

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"

# Цветовая палитра (из components/interface.py)
COLOR_BG = "#0d0d12"
COLOR_SOFT = "#ffb6c1"
COLOR_HOT = "#ff1493"
COLOR_TEXT = "#e8e8ee"
COLOR_DIM = "#6b6b7b"
COLOR_OK = "#7bed9f"
COLOR_ERR = "#ff4d6d"

# Символы (из components/interface.py)
SYM = {
    "prompt": "❯",
    "error": "✖",
    "dot": "◆",
    "line": "━",
    "dash": "—",
    "sep": "·",
    "vline": "│",
    "down": "▼",
    "play": "▶"
}

# Спецификация конфигурации (из components/interface.py)
CONFIG_SPEC = {
    ("api", "url"): "str",
    ("api", "token"): "str",
    ("api", "hours"): "int",
    ("api", "timeout"): "int",
    ("filters", "countries"): "list",
    ("filters", "services"): "list",
    ("filters", "min_delivery"): "float",
    ("selected", "service"): "str",
    ("selected", "country"): "str",
    ("selected", "country_name"): "str",
    ("selected", "operator"): "str",
    ("display", "max_rows"): "int",
    ("display", "sort"): "str",
    ("numbers", "url"): "str",
    ("numbers", "timeout"): "int",
    ("numbers", "count"): "int",  # Новое поле
}

DEFAULT_CONFIG: Dict[str, Dict[str, Any]] = {
    "api": {
        "url": "https://smsmon.onrender.com/api",
        "token": "",
        "hours": 24,
        "timeout": 90,
    },
    "filters": {
        "countries": [],
        "services": [],
        "min_delivery": 0,
    },
    "selected": {
        "service": "",
        "country": "",
        "country_name": "",
        "operator": "",
    },
    "display": {
        "max_rows": 25,
        "sort": "delivery",
    },
    "numbers": {
        "url": "https://number-4xqv.onrender.com",
        "timeout": 60,
        "count": 10,  # Значение по умолчанию
    },
}

# --- Утилиты ---

console = Console(highlight=False)

def _coerce(value: object, kind: str) -> object:
    if kind == "str":
        if not isinstance(value, str):
            raise ValueError
        return value.strip()
    if kind == "list":
        if not isinstance(value, list):
            raise ValueError
        return [item.strip() if isinstance(item, str) else item for item in value if not isinstance(item, str) or item.strip()]
    if kind == "int":
        number = int(value)
        if number <= 0:
            raise ValueError
        return number
    if kind == "float":
        number_f = float(value)
        if number_f < 0:
            raise ValueError
        return number_f
    raise ValueError

def load_config() -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    warnings: List[str] = []
    raw: object = {}

    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                raise ValueError("ожидался JSON-объект")
        except (OSError, ValueError) as exc:
            warnings.append(f"Не удалось прочитать {CONFIG_PATH.name}: {exc}. Использованы значения по умолчанию.")
            raw = {}
    else:
        template = {"_help": "selected — выбранная связка. filters — фильтр. numbers.count — количество номеров."}
        template.update(DEFAULT_CONFIG)
        try:
            CONFIG_PATH.write_text(json.dumps(template, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            warnings.append(f"Не удалось создать {CONFIG_PATH.name}: {exc}")

    config: Dict[str, Dict[str, Any]] = {name: {} for name in DEFAULT_CONFIG}
    for (section, key), kind in CONFIG_SPEC.items():
        default = DEFAULT_CONFIG[section][key]
        block = raw.get(section) if isinstance(raw, dict) else None
        if not isinstance(block, dict) or key not in block:
            config[section][key] = default
            continue
        try:
            config[section][key] = _coerce(block[key], kind)
        except (TypeError, ValueError):
            warnings.append(f"{CONFIG_PATH.name}: неверное значение «{section}.{key}», использовано {default!r}")
            config[section][key] = default

    url = str(config["api"]["url"])
    if not url.lower().startswith(("http://", "https://")):
        warnings.append(f"{CONFIG_PATH.name}: «api.url» должен начинаться с http:// или https://")
        config["api"]["url"] = DEFAULT_CONFIG["api"]["url"]
    
    if config["display"]["sort"] not in ("delivery", "reward"):
        warnings.append(f"{CONFIG_PATH.name}: «display.sort» должен быть delivery или reward")
        config["display"]["sort"] = DEFAULT_CONFIG["display"]["sort"]
        
    if not str(config["numbers"]["url"]).lower().startswith(("http://", "https://")):
        warnings.append(f"{CONFIG_PATH.name}: «numbers.url» должен начинаться с http:// или https://")
        config["numbers"]["url"] = DEFAULT_CONFIG["numbers"]["url"]

    return config, warnings

def print_error(text: str) -> None:
    console.print(f"[bold {COLOR_ERR}]{SYM['error']}[/] [{COLOR_TEXT}]{escape(text)}[/]")

def print_ok(text: str) -> None:
    console.print(f"[bold {COLOR_OK}]{SYM['play']}[/] [{COLOR_TEXT}]{escape(text)}[/]")

# --- API Клиент ---

class NumbersError(Exception):
    pass

class NumbersClient:
    def __init__(self, url: str, login: str, password: str, timeout: int = 60) -> None:
        self.url = url.rstrip("/")
        self.timeout = timeout
        token = base64.b64encode(f"{login}:{password}".encode("utf-8")).decode("ascii")
        self.headers = {
            "Authorization": f"Basic {token}",
            "X-Requested-With": "fetch",
            "User-Agent": "jenny/1.0",
        }

    def _request(self, method: str, path: str, body: Optional[dict] = None, retries: int = 3) -> dict:
        data = None
        headers = dict(self.headers)
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        
        last_error = "неизвестная ошибка"
        for attempt in range(retries):
            try:
                request = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    payload = json.loads(exc.read().decode("utf-8"))
                    detail = str(payload.get("detail") or payload.get("message") or "")
                except Exception:
                    pass
                last_error = f"HTTP {exc.code}: {detail or 'ошибка'}"
                if exc.code < 500 or method != "GET":
                    break
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                last_error = str(exc)
                if method != "GET":
                    break
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
        raise NumbersError(last_error)

    def me(self) -> dict:
        return self._request("GET", "/api/me")

    def create_order(
        self, service: str, country: int, count: int, threads: int = 20, operator: str = ""
    ) -> dict:
        body: Dict[str, Any] = {"service": service, "country": country, "count": count, "threads": threads}
        if operator:
            body["operator"] = operator
        return self._request("POST", "/api/orders", body)

    def order(self, order_id: object) -> dict:
        return self._request("GET", f"/api/orders/{order_id}")

    def sms(self, order_id: object) -> dict:
        return self._request("GET", f"/api/orders/{order_id}/sms")

# --- Логика получения номеров ---

STATUS_TEXT = {
    "running": "идёт выдача",
    "done": "получены все номера",
    "partial": "получена часть номеров",
    "error": "номера не получены",
    "no_stock": "нет в наличии",
    "interrupted": "сервис перезапускался во время выдачи",
}

WAIT_LIMIT_SECONDS = 600  # дольше ждать выдачу не имеет смысла


def ask(prompt: str) -> str:
    """Строка ввода в фирменных цветах. Обычный input() разметку rich не понимает."""
    return console.input(f"[bold {COLOR_HOT}]{SYM['prompt']}[/] [{COLOR_SOFT}]{prompt}:[/] ").strip()


def ask_count(default: int) -> Optional[int]:
    """Спрашивает количество номеров. Enter — значение из конфига."""
    while True:
        raw = console.input(
            f"[bold {COLOR_HOT}]{SYM['prompt']}[/] [{COLOR_SOFT}]Количество "
            f"[{COLOR_DIM}](1–500, Enter = {default})[/]:[/] "
        ).strip()
        if not raw:
            return default
        if raw.isdigit() and 1 <= int(raw) <= 500:
            return int(raw)
        print_error("Нужно целое число от 1 до 500.")


def ask_country(default: str = "", default_name: str = "") -> str:
    """Страна: числовой ID. Enter — значение из конфига (selected.country)."""
    if default:
        shown = f"{default} ({default_name})" if default_name else default
        hint = f"Enter = {shown}"
    else:
        hint = "ID из колонки «ID» в таблице связок"
    while True:
        raw = console.input(
            f"[bold {COLOR_HOT}]{SYM['prompt']}[/] [{COLOR_SOFT}]Страна [{COLOR_DIM}]({escape(hint)})[/]:[/] "
        ).strip()
        if not raw:
            if default:
                return default
            print_error("Укажите ID страны.")
            continue
        if raw.isdigit():
            return raw
        print_error("Нужен числовой ID страны, как в колонке «ID» таблицы связок.")


_OPERATOR_RE = re.compile(r"^\d+(,\d+)*$")


def normalize_operator(raw: str) -> Optional[str]:
    """ID оператора, несколько через запятую («1,3»), либо any. Пусто/any -> "" (любой).

    None, если формат неверный.
    """
    value = raw.replace(" ", "").strip(",").lower()
    if value in ("", "any", "-"):
        return ""
    return value if _OPERATOR_RE.match(value) else None


def ask_operator(default: str = "") -> str:
    """Оператор. Enter — значение из конфига (selected.operator).

    Можно несколько через запятую (1,3); «any» или «-» — любой оператор.
    """
    if default:
        hint = f"Enter = {default}; несколько: 1,3; any — любой"
    else:
        hint = "Enter = любой; несколько: 1,3"
    while True:
        raw = console.input(
            f"[bold {COLOR_HOT}]{SYM['prompt']}[/] [{COLOR_SOFT}]Оператор [{COLOR_DIM}]({escape(hint)})[/]:[/] "
        ).strip()
        if not raw:
            return normalize_operator(default) or ""
        value = normalize_operator(raw)
        if value is not None:
            return value
        print_error("Оператор: ID (1), несколько через запятую (1,3) или any.")


def ask_password(prompt: str = "Пароль") -> str:
    """Пароль без эха. Приглашение рисуем через rich, getpass получает пустую строку."""
    console.print(f"[bold {COLOR_HOT}]{SYM['prompt']}[/] [{COLOR_SOFT}]{prompt}:[/] ", end="")
    return getpass.getpass("")


def wait_order(client: "NumbersClient", order_id: object) -> dict:
    """Ждёт, пока заказ перестанет быть running. Есть лимит по времени."""
    deadline = time.monotonic() + WAIT_LIMIT_SECONDS
    with console.status(f"[{COLOR_SOFT}]Идёт выдача номеров…[/]", spinner="dots", spinner_style=COLOR_HOT):
        while True:
            order = client.order(order_id)
            if str(order.get("status")) != "running":
                return order
            if time.monotonic() > deadline:
                raise NumbersError("выдача идёт слишком долго, проверьте заказ позже")
            time.sleep(1)


def fetch_numbers() -> None:
    """Основная функция получения номеров."""
    cfg, warnings = load_config()

    for warning in warnings:
        print_error(warning)

    numbers_cfg: Dict[str, Any] = cfg["numbers"]
    selected_cfg: Dict[str, Any] = cfg["selected"]

    # 1. Параметры из конфигурации
    service_code = str(selected_cfg.get("service", "")).strip()
    country_id_str = str(selected_cfg.get("country", "")).strip()
    country_name = str(selected_cfg.get("country_name", "")).strip()
    operator = str(selected_cfg.get("operator", "")).strip()

    # Если в selected пусто, пробуем взять из filters
    if not service_code and cfg["filters"]["services"]:
        service_code = str(cfg["filters"]["services"][0]).strip()
    if not country_id_str and cfg["filters"]["countries"]:
        country_id_str = str(cfg["filters"]["countries"][0]).strip()

    # Связка при запуске: сервис -> страна -> оператор.
    # В каждом вопросе Enter берёт значение из config.json (раздел selected), можно ввести своё.
    try:
        service_code = ask_service(console, service_code) or ""
        if not service_code:
            print_error("Не выбран сервис. Создайте папку scripts/<сервис> или заполните selected.service в config.json.")
            return
        country_id_str = ask_country(country_id_str, country_name)
        operator = ask_operator(operator)
    except (KeyboardInterrupt, EOFError):
        console.print()
        return

    country_id = int(country_id_str)
    default_count = int(numbers_cfg.get("count", 10))

    # 2. Авторизация
    try:
        login = ask("Логин")
        if not login:
            print_error("Логин не указан.")
            return
        password = ask_password()
    except (KeyboardInterrupt, EOFError):
        console.print()
        return

    if not password:
        print_error("Пароль не введён.")
        return

    client = NumbersClient(str(numbers_cfg["url"]), login, password, int(numbers_cfg["timeout"]))

    try:
        with console.status(f"[{COLOR_SOFT}]Проверка доступа…[/]", spinner="dots", spinner_style=COLOR_HOT):
            client.me()
        print_ok("Вход выполнен.")

        # 3. Запрос
        count = ask_count(default_count)
        if count is None:
            return
        console.print(f"[{COLOR_DIM}]Сервис:[/] [{COLOR_TEXT}]{escape(service_code)}[/]")
        console.print(f"[{COLOR_DIM}]Страна:[/] [{COLOR_TEXT}]{country_id}[/]")
        console.print(f"[{COLOR_DIM}]Оператор:[/] [{COLOR_TEXT}]{escape(operator) if operator else 'любой'}[/]")
        console.print(f"[{COLOR_DIM}]Количество:[/] [{COLOR_TEXT}]{count}[/]")

        result = client.create_order(
            service_code, country_id, count, threads=min(20, count), operator=operator
        )
        if not result.get("started"):
            print_error(str(result.get("message") or "Выдача не началась."))
            return

        order_id = result.get("id")
        ttl_minutes = int(result.get("number_ttl_minutes") or 20)
        note = result.get("note") or f"Номер действует {ttl_minutes} минут."

        print_ok(f"Заказ {order_id} создан.")
        console.print(f"[{COLOR_DIM}]{escape(str(note))}[/]")

        # 4. Ожидание выдачи
        order = wait_order(client, order_id)
    except NumbersError as exc:
        print_error(f"Ошибка API: {exc}")
        return
    except KeyboardInterrupt:
        console.print(f"\n[{COLOR_DIM}]Прервано.[/]")
        return

    # 5. Результат
    status = str(order.get("status"))
    status_text = STATUS_TEXT.get(status, status)
    received_count = order.get("received", 0)
    requested_count = order.get("requested", count)

    console.print(
        f"[bold {COLOR_SOFT}]Статус:[/] [{COLOR_TEXT}]{escape(status_text)}[/] "
        f"[{COLOR_DIM}]получено {received_count} из {requested_count}[/]"
    )

    if order.get("message"):
        console.print(f"[{COLOR_DIM}]{escape(str(order['message']))}[/]")

    if order.get("unconfirmed"):
        print_error(f"Выдача не подтверждена для {order['unconfirmed']} номеров.")

    numbers = order.get("numbers") or []
    if not numbers:
        print_error("Номера не получены.")
        return

    table = Table(box=box.SIMPLE_HEAD, header_style=f"bold {COLOR_HOT}", border_style=COLOR_DIM)
    table.add_column("#", justify="right", style=COLOR_DIM)
    table.add_column("Номер", style=COLOR_TEXT)

    for index, item in enumerate(numbers, start=1):
        phone = str(item.get("phone", "") if isinstance(item, dict) else item).strip()
        table.add_row(str(index), escape(phone))

    console.print(table)
    print_ok(f"Получено {len(numbers)} номеров.")

    # 6. Скрипты выбранного сервиса (scripts/<код сервиса>/*.py)
    phones = [str(item.get("phone", "") if isinstance(item, dict) else item).strip() for item in numbers]
    phones = [p for p in phones if p]
    # Скрипт получает и номера, и доступ к SMS на них (session.sms(), session.watch(), ...)
    session = SmsSession(
        phones,
        lambda: client.sms(order_id),
        order_id=order_id,
        service=service_code,
        country=country_id,
        operator=operator,
        expires_at=time.time() + ttl_minutes * 60,
    )
    try:
        run_service_scripts(console, service_code, phones, session)
    except (KeyboardInterrupt, EOFError):
        console.print()


def main() -> None:
    fetch_numbers()

if __name__ == "__main__":
    main()
