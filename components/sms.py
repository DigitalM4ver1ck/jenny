"""Сессия заказа для скриптов сервисов: номера и SMS, которые на них приходят.

Скрипт получает объект SmsSession третьим аргументом run(numbers, console, session).
Модуль не зависит от rich и от HTTP-клиента: SMS берутся через переданную функцию fetch.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Union

GRACE_SECONDS = 30     # сколько ещё слушаем SMS после истечения срока номеров
MAX_FETCH_ERRORS = 5   # столько запросов SMS подряд могут упасть, потом ошибка уходит скрипту


def digits(phone: object) -> str:
    """Только цифры: «+7 708 729-16-32» и «77087291632» — один и тот же номер."""
    return re.sub(r"\D", "", str(phone))


@dataclass(frozen=True)
class Sms:
    phone: str
    text: str = ""
    code: str = ""

    def __str__(self) -> str:
        return self.code or self.text


def parse_sms(payload: Any) -> Dict[str, List[Sms]]:
    """Ответ GET /api/orders/<id>/sms -> {номер: [Sms, ...]}.

    Формат SMS у номера терпимый: список словарей, один словарь или просто строка.
    """
    result: Dict[str, List[Sms]] = {}
    items = payload.get("numbers") if isinstance(payload, dict) else None
    for item in items or []:
        if not isinstance(item, dict):
            continue
        phone = str(item.get("phone", "")).strip()
        if not phone:
            continue
        messages = item.get("sms") or []
        if isinstance(messages, (dict, str)):
            messages = [messages]
        found: List[Sms] = []
        for message in messages:
            if isinstance(message, dict):
                text = str(message.get("text") or message.get("message") or message.get("body") or "").strip()
                code = str(message.get("code") or "").strip()
            else:
                text, code = str(message).strip(), ""
            if text or code:
                found.append(Sms(phone, text, code))
        result[phone] = found
    return result


class SmsSession:
    """Заказ глазами скрипта: номера, параметры заказа и доступ к SMS.

    numbers      номера заказа (строки)
    order_id     ID заказа
    service      код сервиса
    country      ID страны
    operator     оператор из запроса ("" — любой)
    expires_at   unix-время, когда номера перестают действовать (или None)

    sms()                    все SMS на данный момент: {номер: [Sms, ...]}
    watch(...)               генератор: каждое новое SMS по мере прихода
    wait_sms(phone, timeout) первое SMS на номер или None
    """

    def __init__(
        self,
        numbers: Sequence[str],
        fetch: Callable[[], Any],
        *,
        order_id: object = "",
        service: str = "",
        country: object = "",
        operator: str = "",
        expires_at: Optional[float] = None,
    ) -> None:
        self.numbers: List[str] = list(numbers)
        self._fetch = fetch
        self.order_id = order_id
        self.service = service
        self.country = country
        self.operator = operator
        self.expires_at = expires_at

    @property
    def seconds_left(self) -> Optional[float]:
        """Сколько секунд ещё живут номера (может быть отрицательным). None — срок неизвестен."""
        return None if self.expires_at is None else self.expires_at - time.time()

    def sms(self) -> Dict[str, List[Sms]]:
        """Один запрос к API. Ключи — номера заказа, у номеров без SMS пустой список.

        API отдаёт только последние 50 SMS аккаунта, так что на больших заказах
        старые SMS могут пропасть из ответа.
        """
        by_digits = {digits(phone): messages for phone, messages in parse_sms(self._fetch()).items()}
        return {phone: by_digits.get(digits(phone), []) for phone in self.numbers}

    def watch(
        self,
        phones: Union[str, Sequence[str], None] = None,
        timeout: Optional[float] = None,
        interval: float = 3.0,
        until_all: bool = True,
    ) -> Iterator[Sms]:
        """Опрашивает API и отдаёт каждое новое SMS ровно один раз.

        phones     за какими номерами следить (по умолчанию — все номера заказа)
        timeout    сколько секунд ждать максимум (None — пока живут номера)
        interval   пауза между запросами, секунды
        until_all  True — закончить, когда SMS пришло на каждый из номеров;
                   False — слушать до таймаута или конца срока номеров

        Ctrl+C поднимает KeyboardInterrupt как обычно. Если API подряд недоступен
        MAX_FETCH_ERRORS раз, последняя ошибка уходит вызывающему.
        """
        if phones is None:
            targets: Sequence[str] = self.numbers
        elif isinstance(phones, str):
            targets = [phones]
        else:
            targets = list(phones)
        wanted = {digits(p) for p in targets}
        seen = set()
        got = set()
        started = time.monotonic()
        errors = 0

        while True:
            try:
                current: Optional[Dict[str, List[Sms]]] = self.sms()
                errors = 0
            except Exception:  # noqa: BLE001  (сеть и API могут моргнуть)
                errors += 1
                if errors >= MAX_FETCH_ERRORS:
                    raise
                current = None

            if current is not None:
                for phone, messages in current.items():
                    key_phone = digits(phone)
                    if key_phone not in wanted:
                        continue
                    for message in messages:
                        key = (key_phone, message.text, message.code)
                        if key in seen:
                            continue
                        seen.add(key)
                        got.add(key_phone)
                        yield message
                if until_all and wanted <= got:
                    return

            left = self.seconds_left
            if left is not None and left < -GRACE_SECONDS:
                return
            pause = interval
            if timeout is not None:
                remaining = timeout - (time.monotonic() - started)
                if remaining <= 0:
                    return
                pause = min(pause, remaining)
            time.sleep(max(pause, 0.0))

    def wait_sms(self, phone: str, timeout: Optional[float] = None, interval: float = 3.0) -> Optional[Sms]:
        """Ждёт первое SMS на номер. None — не дождались (таймаут или вышел срок номера)."""
        for message in self.watch([phone], timeout=timeout, interval=interval):
            return message
        return None
