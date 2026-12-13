"""API выдачи номеров: заказ номеров и чтение SMS.

Логин и пароль спрашиваются каждый раз и нигде не сохраняются.
Полученные номера сохраняются в data/numbers.json (для скрипта).
"""
from __future__ import annotations

import base64
import getpass
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import quote

from rich.markup import escape
from rich.table import Table

from components.interface import (
    BASE_DIR,
    COLOR_DIM,
    COLOR_HOT,
    COLOR_OK,
    COLOR_SOFT,
    COLOR_TEXT,
    TABLE_BOX,
    console,
    load_config,
    print_error,
    SYM,
)

# Сюда пишутся номера последнего заказа, отсюда их читает скрипт
NUMBERS_PATH = BASE_DIR / "data" / "numbers.json"

ERRORS = {
    401: "неверный логин или пароль",
    403: "запрос отклонён (нет заголовка X-Requested-With)",
    404: "заказ не найден или принадлежит другому пользователю",
    422: "неверные поля запроса",
    502: "сервис временно недоступен, повторите позже",
}
STATUS_TEXT = {
    "running": "идёт выдача",
    "done": "получены все номера",
    "partial": "получена часть номеров",
    "error": "номера не получены",
    "no_stock": "нет в наличии",
    "interrupted": "сервис перезапускался во время выдачи",
}


class NumbersError(Exception):
    """Ошибка обращения к API выдачи номеров."""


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
        last = "неизвестная ошибка"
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
                except Exception:  # noqa: BLE001
                    pass
                last = f"HTTP {exc.code}: {ERRORS.get(exc.code, detail or 'ошибка')}"
                if detail and exc.code in ERRORS:
                    last += f" ({detail})"
                # POST не повторяем — заказ мог уже создаться; GET повторяем только при 5xx
                if exc.code < 500 or method != "GET":
                    break
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                last = str(exc)
                if method != "GET":
                    break
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
        raise NumbersError(last)

    def me(self) -> dict:
        return self._request("GET", "/api/me")

    def find_services(self, query: str) -> list:
        return self._request("GET", f"/api/services?q={quote(query)}").get("items", [])

    def create_order(self, service: str, country: int, count: int, threads: int = 20) -> dict:
        body = {"service": service, "country": country, "count": count, "threads": threads}
        return self._request("POST", "/api/orders", body)

    def order(self, order_id: object) -> dict:
        return self._request("GET", f"/api/orders/{order_id}")

    def sms(self, order_id: object) -> dict:
        return self._request("GET", f"/api/orders/{order_id}/sms")


# ---------- сохранение номеров в JSON ----------

def save_numbers(
    order_id: object,
    service: str,
    country: int,
    items: list,
    ttl_minutes: int = 20,
    path: Path = NUMBERS_PATH,
) -> Path:
    """Пишет номера заказа в JSON (перезаписывает прошлый файл).

    Сначала пишем во временный файл и переименовываем, чтобы файл
    никогда не остался записанным наполовину. Кидает OSError.
    """
    received_at = int(time.time())
    phones = [str(item.get("phone", "")).strip() for item in items if item.get("phone")]
    payload = {
        "order_id": str(order_id),
        "service": service,
        "country": country,
        "received_at": received_at,
        "expires_at": received_at + int(ttl_minutes) * 60,
        "numbers": phones,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def load_numbers(only_active: bool = True, path: Path = NUMBERS_PATH) -> Optional[Dict[str, object]]:
    """Читает сохранённые номера. Для скрипта.

    Возвращает словарь из файла или None, если файла нет или он битый.
    only_active=True — у просроченных номеров список "numbers" будет пустым.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or not isinstance(data.get("numbers"), list):
            return None
    except (OSError, ValueError):
        return None
    if only_active and time.time() >= float(data.get("expires_at") or 0):
        data["numbers"] = []
    return data


def active_phones(path: Path = NUMBERS_PATH) -> List[str]:
    """Только номера, у которых ещё не истёк срок. Короткий путь для скрипта."""
    data = load_numbers(only_active=True, path=path)
    return [str(phone) for phone in data["numbers"]] if data else []


# ---------- ввод и вывод ----------

def _ask(prompt: str, default: str = "") -> str:
    suffix = f" \\[{escape(default)}]" if default else ""
    value = console.input(f"[bold {COLOR_HOT}]{SYM['prompt']}[/] [{COLOR_SOFT}]{prompt}{suffix}:[/] ").strip()
    return value or default


def _ask_int(prompt: str, default: int, low: int, high: int) -> Optional[int]:
    raw = _ask(prompt, str(default))
    try:
        value = int(raw)
    except ValueError:
        print_error("Нужно целое число.")
        return None
    if not low <= value <= high:
        print_error(f"Значение должно быть от {low} до {high}.")
        return None
    return value


def _numbers_table(items: list, with_sms: bool) -> Table:
    table = Table(box=TABLE_BOX, header_style=f"bold {COLOR_HOT}", border_style=COLOR_DIM)
    table.add_column("#", justify="right", style=COLOR_DIM)
    table.add_column("Номер", style=COLOR_TEXT)
    if with_sms:
        table.add_column("SMS / код", style=COLOR_OK)
    for index, item in enumerate(items, start=1):
        row = [str(index), escape(str(item.get("phone", "")))]
        if with_sms:
            messages = item.get("sms") or []
            if isinstance(messages, dict):
                messages = [messages]
            texts = []
            for message in messages:
                if isinstance(message, dict):
                    texts.append(escape(str(message.get("code") or message.get("text") or "")))
                else:
                    texts.append(escape(str(message)))
            row.append(", ".join(t for t in texts if t) or "—")
        table.add_row(*row)
    return table


def _wait_order(client: NumbersClient, order_id: object) -> dict:
    with console.status(f"[{COLOR_SOFT}]Идёт выдача номеров…[/]", spinner="dots", spinner_style=COLOR_HOT):
        while True:
            order = client.order(order_id)
            if order.get("status") != "running":
                return order
            time.sleep(1)


def _show_sms(client: NumbersClient, order_id: object) -> None:
    data = client.sms(order_id)
    console.print(
        f"[{COLOR_DIM}]Номеров в заказе: {data.get('total', 0)}, с SMS: {data.get('with_sms', 0)}. "
        f"Доступны только последние 50 SMS аккаунта.[/]"
    )
    console.print(_numbers_table(data.get("numbers", []), with_sms=True))


def order_numbers() -> Optional[bool]:
    """Пункт меню «Получение номеров»."""
    cfg, warnings = load_config()
    for warning in warnings:
        print_error(warning)
    numbers_cfg: Dict[str, object] = cfg["numbers"]

    console.print(f"[bold {COLOR_HOT}]API выдачи номеров[/] [{COLOR_DIM}]{escape(str(numbers_cfg['url']))}[/]")
    try:
        login = _ask("Логин")
        if not login:
            print_error("Логин не указан.")
            return None
        password = getpass.getpass("❯ Пароль: ")
    except (KeyboardInterrupt, EOFError):
        console.print()
        return None

    client = NumbersClient(str(numbers_cfg["url"]), login, password, int(numbers_cfg["timeout"]))  # type: ignore[call-overload]
    try:
        with console.status(f"[{COLOR_SOFT}]Проверка доступа…[/]", spinner="dots", spinner_style=COLOR_HOT):
            me = client.me()
        console.print(f"[{COLOR_OK}]Вход выполнен.[/] [{COLOR_DIM}]{escape(json.dumps(me, ensure_ascii=False))}[/]")

        service = _ask("Код сервиса (? — поиск по названию)", str(cfg["selected"]["service"]))
        if service == "?" or not service:
            query = _ask("Название или код для поиска")
            items = client.find_services(query)
            for item in items[:20]:
                console.print(f"[{COLOR_TEXT}]{escape(str(item.get('code')))}[/] [{COLOR_DIM}]{escape(str(item.get('name')))}[/]")
            service = _ask("Код сервиса")
            if not service:
                return None

        default_country = str(cfg["selected"]["country"])
        country = _ask_int("ID страны", int(default_country) if default_country.isdigit() else 0, 0, 10_000)
        if country is None:
            return None
        count = _ask_int("Сколько номеров (1–500)", 1, 1, 500)
        if count is None:
            return None
        threads = _ask_int("Потоков (1–200)", min(20, count), 1, 200)
        if threads is None:
            return None

        result = client.create_order(service, country, count, threads)
        console.print(f"[{COLOR_DIM}]{escape(str(result.get('message') or ''))}[/]")
        if not result.get("started"):
            print_error(str(result.get("message") or "Выдача не началась."))
            return None
        order_id = result.get("id")
        ttl_minutes = int(result.get("number_ttl_minutes") or 20)
        note = result.get("note") or f"Номер действует {ttl_minutes} минут."
        console.print(f"[{COLOR_OK}]Заказ {escape(str(order_id))} создан.[/] [{COLOR_DIM}]{escape(str(note))}[/]")

        order = _wait_order(client, order_id)
        status = str(order.get("status"))
        console.print(
            f"[bold {COLOR_SOFT}]Статус:[/] [{COLOR_TEXT}]{escape(STATUS_TEXT.get(status, status))}[/] "
            f"[{COLOR_DIM}]получено {order.get('received', 0)} из {order.get('requested', count)}[/]"
        )
        if order.get("message"):
            console.print(f"[{COLOR_DIM}]{escape(str(order['message']))}[/]")
        if order.get("unconfirmed"):
            print_error(f"Выдача не подтверждена для {order['unconfirmed']} номеров — обратитесь к администратору.")
        numbers = order.get("numbers") or []
        if numbers:
            console.print(_numbers_table(numbers, with_sms=False))
            try:
                saved = save_numbers(order_id, service, country, numbers, ttl_minutes)
                console.print(f"[{COLOR_OK}]Номера сохранены:[/] [{COLOR_DIM}]{escape(str(saved))}[/]")
            except OSError as exc:
                print_error(f"Не удалось сохранить номера: {exc}")
        else:
            return None

        while True:
            answer = _ask("Enter — проверить SMS, 0 — вернуться в меню", "")
            if answer == "0":
                return None
            _show_sms(client, order_id)
    except NumbersError as exc:
        print_error(f"Ошибка API: {exc}")
    except KeyboardInterrupt:
        console.print(f"[{COLOR_DIM}]Прервано.[/]")
    return None