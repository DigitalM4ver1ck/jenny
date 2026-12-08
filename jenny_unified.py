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
import json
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

    def create_order(self, service: str, country: int, count: int, threads: int = 20) -> dict:
        body = {"service": service, "country": country, "count": count, "threads": threads}
        return self._request("POST", "/api/orders", body)

    def order(self, order_id: object) -> dict:
        return self._request("GET", f"/api/orders/{order_id}")

    def sms(self, order_id: object) -> dict:
        return self._request("GET", f"/api/orders/{order_id}/sms")

# --- Логика получения номеров ---

def fetch_numbers() -> None:
    """Основная функция получения номеров."""
    cfg, warnings = load_config()
    
    for warning in warnings:
        print_error(warning)

    numbers_cfg: Dict[str, Any] = cfg["numbers"]
    selected_cfg: Dict[str, Any] = cfg["selected"]

    # 1. Чтение параметров конфигурации
    service_code = str(selected_cfg.get("service", "")).strip()
    country_id_str = str(selected_cfg.get("country", "")).strip()
    
    # Если в selected пусто, пробуем взять из filters или defaults
    if not service_code:
        service_code = str(cfg["filters"]["services"][0]) if cfg["filters"]["services"] else ""
    
    if not country_id_str:
        country_id_str = str(cfg["filters"]["countries"][0]) if cfg["filters"]["countries"] else ""

    # Парсинг ID страны
    try:
        country_id = int(country_id_str) if country_id_str.isdigit() else 0
    except ValueError:
        country_id = 0

    # Получение количества номеров
    count = int(numbers_cfg.get("count", 10))
    
    # Авторизация
    login = input(f"[bold {COLOR_HOT}]{SYM['prompt']}[/] [{COLOR_SOFT}]Логин:[/] ").strip()
    if not login:
        print_error("Логин не указан.")
        return

    import getpass
    password = getpass.getpass("❯ Пароль: ")
    
    if not login or not password:
        print_error("Логин или пароль не введены.")
        return

    client = NumbersClient(str(numbers_cfg["url"]), login, password, int(numbers_cfg["timeout"]))

    try:
        with console.status(f"[{COLOR_SOFT}]Проверка доступа…[/]", spinner="dots", spinner_style=COLOR_HOT):
            me = client.me()
        print_ok("Вход выполнен.")
    except NumbersError as exc:
        print_error(f"Ошибка авторизации: {exc}")
        return

    # Формирование запроса
    print(f"[{COLOR_DIM}]Сервис:[/] [{COLOR_TEXT}]{escape(service_code)}[/]")
    print(f"[{COLOR_DIM}]Страна:[/] [{COLOR_TEXT}]{escape(str(country_id))}[/]")
    print(f"[{COLOR_DIM}]Количество:[/] [{COLOR_TEXT}]{count}[/]")

    try:
        result = client.create_order(service_code, country_id, count, threads=min(20, count))
    except NumbersError as exc:
        print_error(f"Ошибка создания заказа: {exc}")
        return

    if not result.get("started"):
        print_error(str(result.get("message") or "Выдача не началась."))
        return

    order_id = result.get("id")
    ttl_minutes = int(result.get("number_ttl_minutes") or 20)
    note = result.get("note") or f"Номер действует {ttl_minutes} минут."
    
    print_ok(f"Заказ {order_id} создан.")
    print(f"[{COLOR_DIM}]{note}[/]")

    # Ожидание выдачи
    print(f"[{COLOR_SOFT}]Идёт выдача номеров…[/]")
    while True:
        try:
            order = client.order(order_id)
        except NumbersError as exc:
            print_error(f"Ошибка проверки статуса: {exc}")
            return

        status = str(order.get("status"))
        if status != "running":
            break
        time.sleep(1)

    # Обработка результата
    status_text_map = {
        "running": "идёт выдача",
        "done": "получены все номера",
        "partial": "получена часть номеров",
        "error": "номера не получены",
        "no_stock": "нет в наличии",
        "interrupted": "сервис перезапускался во время выдачи",
    }
    status_text = status_text_map.get(status, status)
    
    received_count = order.get("received", 0)
    requested_count = order.get("requested", count)
    
    print(f"[bold {COLOR_SOFT}]Статус:[/] [{COLOR_TEXT}]{status_text}[/] [{COLOR_DIM}]получено {received_count} из {requested_count}[/]")
    
    if order.get("message"):
        print(f"[{COLOR_DIM}]{order['message']}[/]")
        
    if order.get("unconfirmed"):
        print_error(f"Выдача не подтверждена для {order['unconfirmed']} номеров.")

    numbers = order.get("numbers") or []
    
    if not numbers:
        print_error("Номера не получены.")
        return

    # Вывод таблицы
    table = Table(box=box.SIMPLE_HEAD, header_style=f"bold {COLOR_HOT}", border_style=COLOR_DIM)
    table.add_column("#", justify="right", style=COLOR_DIM)
    table.add_column("Номер", style=COLOR_TEXT)
    
    for index, item in enumerate(numbers, start=1):
        phone = str(item.get("phone", "")).strip()
        table.add_row(str(index), escape(phone))
        
    console.print(table)
    print_ok(f"Получено {len(numbers)} номеров.")

def main() -> None:
    fetch_numbers()

if __name__ == "__main__":
    main()
