"""Прокси: отдельное окно браузера, которое ходит в сеть через выбранную страну.

Остальной компьютер и обычный браузер не затрагиваются. Логин и пароль прокси
(если есть) спросит сам браузер, JENNY их не хранит.

Для страны можно добавить несколько прокси, берётся первый живой.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path
from typing import NamedTuple, Optional

from components.interface import (
    COLOR_DIM,
    COLOR_HOT,
    COLOR_OK,
    COLOR_SOFT,
    COLOR_TEXT,
    SYM,
    console,
    print_error,
)


class Proxy(NamedTuple):
    country: str
    code: str      # часть имени папки профиля
    scheme: str    # "http" или "socks5"
    host: str
    port: int
    auth: bool = False  # True — нужен логин и пароль (спросит браузер)


# Новый прокси — отдельной строкой сюда.
# Страны в меню идут в порядке появления в списке, прокси внутри страны пробуются сверху вниз.
PROXIES = [
    Proxy("Казахстан", "kz", "http", "37.151.92.114", 3128, auth=True),
    Proxy("Казахстан", "kz", "socks5", "188.0.153.235", 1080),

    Proxy("Австрия", "at", "socks5", "176.9.107.170", 1083),

    Proxy("Гонконг", "hk", "socks5", "123.58.219.171", 10808),
    Proxy("Гонконг", "hk", "socks5", "223.254.131.51", 10802),

    Proxy("Греция", "gr", "socks5", "84.205.229.213", 8080),

    Proxy("Индия", "in", "http", "103.244.243.155", 3128),

    Proxy("Индонезия", "id", "socks5", "210.79.191.99", 1080),
    Proxy("Индонезия", "id", "http", "103.165.41.114", 3128),

    Proxy("Камерун", "cm", "http", "102.244.78.61", 8090),
    Proxy("Камерун", "cm", "http", "102.244.78.61", 8081),

    Proxy("Мексика", "mx", "socks5", "103.88.234.239", 40004),
    Proxy("Мексика", "mx", "socks5", "103.88.234.239", 40011),

    Proxy("Новая Зеландия", "nz", "socks5", "5.75.133.113", 10805),

    Proxy("Саудовская Аравия", "sa", "socks5", "130.94.58.104", 1080),

    Proxy("Сингапур", "sg", "http", "8.219.97.248", 80),

    Proxy("США", "us", "socks5", "69.87.200.101", 20167),
    Proxy("США", "us", "socks5", "104.222.245.104", 20000),

    Proxy("Финляндия", "fi", "socks5", "31.77.105.154", 1080),

    Proxy("Франция", "fr", "socks5", "137.74.12.203", 1080),

    Proxy("Чехия", "cz", "socks5", "49.13.22.249", 10813),

    Proxy("Швеция", "se", "socks5", "171.25.158.95", 1080),

    Proxy("ЮАР", "za", "http", "20.33.10.132", 80),
    Proxy("ЮАР", "za", "http", "20.33.10.79", 80),

    Proxy("Южная Корея", "kr", "socks5", "183.106.215.208", 1080),
    Proxy("Южная Корея", "kr", "socks5", "183.98.112.223", 1080),

    Proxy("Япония", "jp", "socks5", "176.32.70.190", 1080),
]

CHECK_HOST = "api.ipify.org"
CHECK_PAGE = f"https://{CHECK_HOST}"  # покажет IP браузера


def countries() -> dict:
    """Страны в порядке появления в PROXIES: {код: [прокси, ...]}."""
    grouped: dict = {}
    for proxy in PROXIES:
        grouped.setdefault(proxy.code, []).append(proxy)
    return grouped


def _check_http(proxy: Proxy, timeout: float) -> None:
    request = f"CONNECT {CHECK_HOST}:443 HTTP/1.1\r\nHost: {CHECK_HOST}:443\r\n\r\n".encode()
    with socket.create_connection((proxy.host, proxy.port), timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(request)
        with sock.makefile("rb") as stream:
            status = stream.readline(200)
    # 407 — прокси жив и просит пароль (подходит только при auth=True)
    accepted = [b"200", b"407"] if proxy.auth else [b"200"]
    if not status.startswith(b"HTTP/") or status.split()[1:2] not in [[code] for code in accepted]:
        raise OSError("по этому адресу отвечает не прокси или он не пускает наружу")


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise OSError("прокси оборвал соединение")
        data += chunk
    return data


def _check_socks5(proxy: Proxy, timeout: float) -> None:
    with socket.create_connection((proxy.host, proxy.port), timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(b"\x05\x01\x00")  # SOCKS5, один метод: без пароля
        reply = _recv_exact(sock, 2)
        if reply[0] != 5:
            raise OSError("по этому адресу отвечает не SOCKS5-прокси")
        if reply[1] != 0:
            raise OSError("прокси требует логин и пароль, а Chrome так не умеет")
        host = CHECK_HOST.encode()
        sock.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host + (443).to_bytes(2, "big"))
        answer = _recv_exact(sock, 4)
        if answer[1] != 0:
            raise OSError("прокси не пускает наружу")


def check_proxy(proxy: Proxy, timeout: float = 10) -> None:
    """Проверяет, что прокси отвечает и пускает наружу, иначе OSError."""
    if proxy.scheme == "socks5":
        _check_socks5(proxy, timeout)
    else:
        _check_http(proxy, timeout)


def find_working(options: list) -> Optional[Proxy]:
    """Первый живой прокси или None."""
    for proxy in options:
        try:
            check_proxy(proxy)
        except OSError:
            continue
        return proxy
    return None


def find_browser() -> Optional[str]:
    """Ищет Chrome, затем Edge (Windows и Linux)."""
    if os.name == "nt":
        roots = [os.environ.get(name) for name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        for relative in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
            for root in roots:
                if root and (path := Path(root) / relative).is_file():
                    return str(path)
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "chrome", "msedge"):
        if found := shutil.which(name):
            return found
    return None


def browser_command(browser: str, proxy: Proxy) -> list:
    # нужен отдельный профиль, иначе уже открытый браузер проигнорирует прокси
    profile = Path.home() / ".jenny" / f"browser-{proxy.code}"
    return [
        browser,
        f"--user-data-dir={profile}",
        f"--proxy-server={proxy.scheme}://{proxy.host}:{proxy.port}",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",  # WebRTC не должен светить реальный IP
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        CHECK_PAGE,
    ]


def connect_proxy() -> Optional[bool]:
    """Пункт меню «Прокси»."""
    grouped = countries()
    codes = list(grouped)

    console.print(f"[bold {COLOR_HOT}]Выберите страну[/]")
    for number, code in enumerate(codes, start=1):
        console.print(f"[bold {COLOR_HOT}]{number}.[/] [{COLOR_TEXT}]{grouped[code][0].country}[/]")
    try:
        raw = console.input(
            f"[bold {COLOR_HOT}]{SYM['prompt']}[/] [{COLOR_SOFT}]Номер (Enter — назад):[/] "
        ).strip()
    except (KeyboardInterrupt, EOFError):
        console.print()
        return False
    if not raw:
        return False
    if not raw.isdigit() or not 1 <= int(raw) <= len(codes):
        print_error("Нет такого пункта.")
        return None
    options = grouped[codes[int(raw) - 1]]

    with console.status(f"[{COLOR_SOFT}]Проверка прокси…[/]", spinner="dots", spinner_style=COLOR_HOT):
        proxy = find_working(options)
    if proxy is None:
        print_error(f"Прокси недоступен: {options[0].country} (проверено: {len(options)}).")
        return None

    browser = find_browser()
    if not browser:
        print_error("Не найден Chrome или Edge.")
        return None
    try:
        subprocess.Popen(
            browser_command(browser, proxy), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    except OSError as exc:
        print_error(f"Не удалось запустить браузер: {exc}")
        return None

    console.print(f"[{COLOR_OK}]Открыто окно браузера: {proxy.country}.[/]")
    hint = ""
    if proxy.auth:
        hint = "Введите в нём логин и пароль прокси. "
    console.print(
        f"[{COLOR_DIM}]{hint}На странице появится IP прокси (у части прокси он отличается от "
        f"адреса {proxy.host}). Чтобы отключиться, закройте это окно.[/]"
    )
    return None
