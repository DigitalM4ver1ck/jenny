"""Оформление, config.json, меню и главный цикл."""

from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from rich import box
from rich.align import Align
from rich.console import Console
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text


APP_NAME = "JENNY"
APP_VERSION = "1.0"
APP_STATUS = "Ready"
APP_AUTHOR = "JENNY"

NOT_IMPLEMENTED_MSG = "Функция пока не добавлена"

RGB = Tuple[int, int, int]

# Палитра
SOFT: RGB = (255, 182, 193)    # нежно-розовый
HOT: RGB = (255, 20, 147)      # ярко-розовый
WHITE: RGB = (255, 255, 255)
BG: RGB = (13, 13, 18)

COLOR_BG = "#0d0d12"
COLOR_SOFT = "#ffb6c1"
COLOR_HOT = "#ff1493"
COLOR_TEXT = "#e8e8ee"
COLOR_DIM = "#6b6b7b"
COLOR_OK = "#7bed9f"
COLOR_ERR = "#ff4d6d"

BASE_DIR = Path(__file__).resolve().parent.parent  # папка, где лежит jenny.py

# создаётся при первом запуске
CONFIG_PATH = BASE_DIR / "config.json"

console = Console(highlight=False)

try:
    console.set_window_title(APP_NAME)
except Exception:  # noqa: BLE001
    pass


def _supports_unicode() -> bool:
    try:
        "█▀▄╗║━◆❯✖—░▒▓·│▼".encode(console.encoding or "ascii")
        return True
    except (UnicodeEncodeError, LookupError):
        return False


UNICODE = _supports_unicode()

if UNICODE:
    SYM = {"prompt": "❯", "error": "✖", "dot": "◆", "line": "━", "dash": "—", "sep": "·", "vline": "│", "down": "▼", "play": "▶"}
    PANEL_BOX = box.ROUNDED
    TABLE_BOX = box.SIMPLE_HEAD
    GLITCH = "░▒▓█▌▐"
else:
    SYM = {"prompt": ">", "error": "x", "dot": "*", "line": "-", "dash": "-", "sep": "|", "vline": "|", "down": "v", "play": ">"}
    PANEL_BOX = box.ASCII
    TABLE_BOX = box.ASCII
    GLITCH = "#%&*+"


DEFAULT_CONFIG: Dict[str, Dict[str, object]] = {
    "api": {
        "url": "https://smsmon.onrender.com/api",
        "token": "",        # пусто, если токен не нужен
        "hours": 24,        # за сколько часов брать статистику
        "timeout": 90,      # Render просыпается долго
    },
    "filters": {
        "countries": [],    # пусто = все, например ["Kazakhstan", 2]
        "services": [],     # пусто = все, например ["ChatGPT", "fb"]
        "min_delivery": 0,  # минимальная средняя доставка, %
    },
    "selected": {
        "service": "",      # код сервиса (пишется из «Актуальных связок»)
        "country": "",      # ID страны
        "country_name": "", # название страны
        "operator": "",     # оператор (пусто = без оператора)
    },
    "display": {
        "max_rows": 25,     # максимум строк в таблице
        "sort": "delivery", # "delivery" или "reward"
    },
    "numbers": {
        "url": "https://number-4xqv.onrender.com",  # адрес API номеров
        "timeout": 60,      # таймаут запроса, сек
        "count": 10,        # сколько номеров заказывать по умолчанию (1–500)
    },
}

SORT_MODES = ("delivery", "reward")

# (раздел, ключ) -> тип; по этому списку проверяем конфиг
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
    ("numbers", "count"): "int",
}


def _coerce(value: object, kind: str) -> object:
    """Приводит значение к типу или кидает ValueError."""
    if kind == "str":
        if not isinstance(value, str):
            raise ValueError
        return value.strip()
    if kind == "list":
        if not isinstance(value, list):
            raise ValueError
        return [item.strip() if isinstance(item, str) else item for item in value
                if not isinstance(item, str) or item.strip()]
    if kind == "bool":
        if isinstance(value, bool):
            return value
        raise ValueError
    if isinstance(value, bool) or value is None:
        raise ValueError
    if kind == "int":
        number = int(value)  # type: ignore[call-overload]
        if number <= 0:
            raise ValueError
        return number
    if kind == "float":
        number_f = float(value)  # type: ignore[arg-type]
        if number_f < 0:
            raise ValueError
        return number_f
    raise ValueError


def _expand_env(value: object) -> object:
    """Подставляет ${VAR} из переменных окружения."""
    import os
    import re

    if isinstance(value, str):
        return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda match: os.environ.get(match.group(1), ""), value)
    if isinstance(value, dict):
        return {key: _expand_env(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    return value


def load_config() -> Tuple[Dict[str, Dict[str, object]], List[str]]:
    """Читает config.json. Возвращает (настройки, предупреждения).

    Нет файла — создаём. Файл битый или значения кривые — берём дефолты.
    """
    warnings: List[str] = []
    raw: object = {}

    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                raise ValueError("ожидался JSON-объект")
        except (OSError, ValueError) as exc:
            warnings.append(
                f"Не удалось прочитать {CONFIG_PATH.name}: {exc}. Использованы значения по умолчанию."
            )
            raw = {}
    else:
        template = {"_help": "selected — выбранная связка (пишется программой). filters — необязательный фильтр таблицы: пустой список = без фильтра, значения — названием или ID/кодом."}
        template.update(DEFAULT_CONFIG)  # type: ignore[arg-type]
        try:
            CONFIG_PATH.write_text(
                json.dumps(template, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            warnings.append(f"Не удалось создать {CONFIG_PATH.name}: {exc}")

    raw = _expand_env(raw)  # type: ignore[assignment]
    config: Dict[str, Dict[str, object]] = {name: {} for name in DEFAULT_CONFIG}
    for (section, key), kind in CONFIG_SPEC.items():
        default = _expand_env(DEFAULT_CONFIG[section][key])
        block = raw.get(section) if isinstance(raw, dict) else None  # type: ignore[union-attr]
        if not isinstance(block, dict) or key not in block:
            config[section][key] = default
            continue
        try:
            config[section][key] = _coerce(block[key], kind)
        except (TypeError, ValueError):
            warnings.append(
                f"{CONFIG_PATH.name}: неверное значение «{section}.{key}», использовано {default!r}"
            )
            config[section][key] = default

    url = str(config["api"]["url"])
    if not url.lower().startswith(("http://", "https://")):
        warnings.append(f"{CONFIG_PATH.name}: «api.url» должен начинаться с http:// или https://")
        config["api"]["url"] = DEFAULT_CONFIG["api"]["url"]
    if config["display"]["sort"] not in SORT_MODES:
        warnings.append(
            f"{CONFIG_PATH.name}: «display.sort» должен быть delivery или reward, использовано delivery"
        )
        config["display"]["sort"] = DEFAULT_CONFIG["display"]["sort"]
    if not str(config["numbers"]["url"]).lower().startswith(("http://", "https://")):
        warnings.append(f"{CONFIG_PATH.name}: «numbers.url» должен начинаться с http:// или https://")
        config["numbers"]["url"] = DEFAULT_CONFIG["numbers"]["url"]
    if not 1 <= int(config["numbers"]["count"]) <= 500:  # type: ignore[call-overload]
        warnings.append(f"{CONFIG_PATH.name}: «numbers.count» должен быть от 1 до 500, использовано 10")
        config["numbers"]["count"] = DEFAULT_CONFIG["numbers"]["count"]

    return config, warnings


class ConfigError(Exception):
    """Не удалось изменить config.json."""


def update_config(changes: Dict[Tuple[str, str], object]) -> None:
    """Меняет отдельные ключи в config.json, остальное не трогает."""
    try:
        raw: object = {}
        if CONFIG_PATH.exists():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError("ожидался JSON-объект")
    except (OSError, ValueError) as exc:
        raise ConfigError(
            f"{CONFIG_PATH.name} не читается ({exc}) — исправьте или удалите файл"
        ) from exc

    for (section, key), value in changes.items():
        block = raw.get(section)
        if not isinstance(block, dict):
            block = {}
            raw[section] = block
        block[key] = value

    tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    try:
        tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(CONFIG_PATH)
    except OSError as exc:
        raise ConfigError(f"не удалось записать {CONFIG_PATH.name}: {exc}") from exc


# Большой логотип. Символы ╗ ╝ ║ ═ рисуем темнее — получается тень.
BIG_LOGO = [
    "     ██╗███████╗███╗   ██╗███╗   ██╗██╗   ██╗",
    "     ██║██╔════╝████╗  ██║████╗  ██║╚██╗ ██╔╝",
    "     ██║█████╗  ██╔██╗ ██║██╔██╗ ██║ ╚████╔╝ ",
    "██   ██║██╔══╝  ██║╚██╗██║██║╚██╗██║  ╚██╔╝  ",
    "╚█████╔╝███████╗██║ ╚████║██║ ╚████║   ██║   ",
    " ╚════╝ ╚══════╝╚═╝  ╚═══╝╚═╝  ╚═══╝   ╚═╝   ",
]
SHADOW_CHARS = set("╗╔╝╚║═")

# Маленький логотип для узких окон
_COMPACT_FONT = {
    "J": ["  █", "  █", "█▄█"],
    "E": ["███", "██▄", "███"],
    "N": ["█▄ █", "█ ▀█", "█  █"],
    "Y": ["█ █", "▀█▀", " █ "],
}


def _build_compact(word: str) -> List[str]:
    rows = ["", "", ""]
    for index, letter in enumerate(word):
        for row in range(3):
            rows[row] += ("" if index == 0 else " ") + _COMPACT_FONT[letter][row]
    if not UNICODE:
        table = str.maketrans({"█": "#", "▀": "^", "▄": "_"})
        rows = [row.translate(table) for row in rows]
    return rows


COMPACT_LOGO = _build_compact(APP_NAME)
TINY_LOGO = ["J E N N Y"]


@dataclass(frozen=True)
class Layout:
    """Размеры и отступы под текущее окно."""

    logo: List[str]
    pad_y: int
    top_gap: int
    panel_width: int
    wide: bool          # хватает ли ширины на две колонки


def compute_layout() -> Layout:
    """Размер окна читаем при каждой отрисовке."""
    width, height = console.size

    wide = width >= 72
    # в узком окне настройки идут ниже, это лишние строки
    extra = 1 if wide else 7

    if UNICODE and width >= 48 and height >= 26 + extra:
        logo = BIG_LOGO
    elif width >= 23 and height >= 22 + extra:
        logo = COMPACT_LOGO
    else:
        logo = TINY_LOGO

    if wide:
        panel_width = min(width - 2, 76)
    else:
        panel_width = min(width, max(22, min(width - 2, 56)))

    return Layout(
        logo=logo,
        pad_y=1 if height >= 32 + extra else 0,
        top_gap=1 if height >= 24 else 0,
        panel_width=panel_width,
        wide=wide,
    )


@dataclass
class MenuItem:
    """Пункт меню. Новый пункт добавляется в build_menu() в jenny.py."""

    title: str
    action: Callable[[], Optional[bool]]   # вернёт False — паузу «Нажмите Enter» не делаем
    is_exit: bool = False


@dataclass
class ExtraBlock:
    """Кнопка-блок справа от меню со своей горячей клавишей (в нумерацию меню не входит)."""

    key: str                                # горячая клавиша, например "s"
    label: str                              # подпись, например "Запуск"
    action: Callable[[], Optional[bool]]    # вернёт False — паузу «Нажмите Enter» не делаем


def print_error(text: str) -> None:
    console.print(f"[bold {COLOR_ERR}]{SYM['error']}[/] [{COLOR_TEXT}]{escape(text)}[/]")


def _blend(a: RGB, b: RGB, t: float) -> RGB:
    t = max(0.0, min(1.0, t))
    return (
        round(a[0] + (b[0] - a[0]) * t),
        round(a[1] + (b[1] - a[1]) * t),
        round(a[2] + (b[2] - a[2]) * t),
    )


def _style(color: RGB, bold: bool = True) -> str:
    return f"{'bold ' if bold else ''}#{color[0]:02x}{color[1]:02x}{color[2]:02x}"


def logo_frame(
    lines: List[str],
    reveal: Optional[int] = None,
    shine: Optional[int] = None,
) -> Text:
    """Один кадр логотипа.

    reveal — до какой колонки логотип уже проявился (дальше бегут глитч-символы),
    shine — положение блика. Без параметров — готовый логотип.
    """
    width = max(len(line) for line in lines)
    height = len(lines)
    glitch_width = 3
    glitch_color = _blend(HOT, BG, 0.45)

    frame = Text(no_wrap=True, overflow="crop")
    for y, line in enumerate(lines):
        for x, char in enumerate(line.ljust(width)):
            if char == " ":
                frame.append(" ")
                continue

            if reveal is not None and x > reveal:
                if x <= reveal + glitch_width:
                    frame.append(random.choice(GLITCH), style=_style(glitch_color, bold=False))
                else:
                    frame.append(" ")
                continue

            # градиент: больше слева направо, чуть сверху вниз
            t = 0.85 * x / max(width - 1, 1) + 0.15 * y / max(height - 1, 1)
            color = _blend(SOFT, HOT, t)

            if char in SHADOW_CHARS:
                color = _blend(color, BG, 0.5)  # тень темнее

            if shine is not None:
                distance = abs((x + y * 2) - shine)
                strength = max(0.0, 1.0 - distance / 5.0)
                if strength:
                    color = _blend(color, WHITE, strength * 0.85)

            frame.append(char, style=_style(color))

        if y < height - 1:
            frame.append("\n")
    return frame


def animate_logo(lines: List[str]) -> None:
    """Появление логотипа: глитч, потом блик."""
    width = max(len(line) for line in lines)
    height = len(lines)

    with Live(
        Align.center(logo_frame(lines, reveal=-4)),
        console=console,
        auto_refresh=False,
        transient=False,
    ) as live:
        for reveal in range(-4, width + 1, 2):
            live.update(Align.center(logo_frame(lines, reveal=reveal)), refresh=True)
            time.sleep(0.02)

        for shine in range(-6, width + height * 2 + 6, 2):
            live.update(Align.center(logo_frame(lines, shine=shine)), refresh=True)
            time.sleep(0.014)

        live.update(Align.center(logo_frame(lines)), refresh=True)


def divider(width: int) -> Text:
    """Линия с ромбом по центру, цвет плавно меняется."""
    width = max(width, 5)
    left = (width - 3) // 2
    right = width - 3 - left
    raw = SYM["line"] * left + f" {SYM['dot']} " + SYM["line"] * right

    text = Text(no_wrap=True)
    for index, char in enumerate(raw):
        t = 1.0 - abs(2.0 * index / max(width - 1, 1) - 1.0)
        text.append(char, style=_style(_blend(SOFT, HOT, t)))
    return text


def clear_screen() -> None:
    console.clear()


def _pause(animate: bool, seconds: float = 0.12) -> None:
    if animate:
        time.sleep(seconds)


def make_panel(content, title: str, border: str, layout: Layout, subtitle: str = "") -> Align:
    return Align.center(
        Panel(
            content,
            title=f"[bold {COLOR_HOT}]{title}[/]",
            subtitle=f"[{COLOR_DIM}]{subtitle}[/]" if subtitle else None,
            border_style=border,
            box=PANEL_BOX,
            style=f"on {COLOR_BG}",
            padding=(layout.pad_y, 3),
            width=layout.panel_width,
        )
    )


def render_logo_block(layout: Layout, animate: bool) -> None:
    for _ in range(layout.top_gap):
        console.print()

    shown = False
    if animate and console.is_terminal and not console.is_dumb_terminal:
        try:
            animate_logo(layout.logo)
            shown = True
        except KeyboardInterrupt:
            clear_screen()
            for _ in range(layout.top_gap):
                console.print()
        except Exception:  # noqa: BLE001 — анимация не критична
            clear_screen()
            for _ in range(layout.top_gap):
                console.print()

    if not shown:
        console.print(Align.center(logo_frame(layout.logo)))

    logo_width = max(len(line) for line in layout.logo)
    console.print(Align.center(divider(min(logo_width, layout.panel_width))))


def _kv_table(rows: List[Tuple[str, Text]], expand: bool = False) -> Table:
    table = Table.grid(padding=(0, 2), expand=expand)
    table.add_column(justify="right", style=COLOR_DIM, no_wrap=True)
    table.add_column(style=COLOR_TEXT, no_wrap=True, overflow="ellipsis", ratio=1 if expand else None)
    for label, value in rows:
        table.add_row(label, value)
    return table


def _list_text(items: object) -> str:
    return ", ".join(map(str, items)) if items else "все"  # type: ignore[call-overload]


def _selected_country_text(cfg: Dict[str, Dict[str, object]]) -> str:
    country_id = str(cfg["selected"]["country"])
    name = str(cfg["selected"]["country_name"])
    if not country_id:
        return "не выбрана"
    return f"{name} ({country_id})" if name else country_id


def settings_rows(cfg: Dict[str, Dict[str, object]]) -> List[Tuple[str, Text]]:
    """Настройки для панели «Информация»."""
    filters = cfg["filters"]
    min_delivery = float(filters["min_delivery"])  # type: ignore[arg-type]
    token = (
        Text("задан", style=COLOR_OK) if cfg["api"]["token"] else Text("не задан", style=COLOR_DIM)
    )
    return [
        ("Сервис", Text(str(cfg["selected"]["service"]) or "не выбран")),
        ("Страна", Text(_selected_country_text(cfg))),
        ("Оператор", Text(str(cfg["selected"]["operator"]) or "не выбран")),
        ("Количество", Text(str(cfg["numbers"]["count"]))),
        ("Мин. доставка", Text(f"{min_delivery:g}%" if min_delivery > 0 else "без порога")),
        ("Токен API", token),
    ]


def render_info_panel(layout: Layout, cfg: Dict[str, Dict[str, object]]) -> None:
    about = [
        ("Название", Text(APP_NAME, style=f"bold {COLOR_SOFT}")),
        ("Версия", Text(APP_VERSION)),
        ("Статус", Text(APP_STATUS, style=f"bold {COLOR_OK}")),
        ("Автор", Text(APP_AUTHOR)),
    ]
    settings = settings_rows(cfg)

    if layout.wide:
        # слева о программе, справа настройки
        content = Table.grid(padding=(0, 2), expand=True)
        content.add_column(no_wrap=True)
        content.add_column(no_wrap=True, width=1)
        content.add_column(ratio=1)
        content.add_row(
            _kv_table(about),
            Text("\n".join([SYM["vline"]] * len(settings)), style=COLOR_DIM),
            _kv_table(settings, expand=True),
        )
    else:
        content = _kv_table(about + [("", Text(""))] + settings)

    console.print(make_panel(content, "ИНФОРМАЦИЯ", COLOR_HOT, layout))


SIDE_WIDTH = 18  # ширина боковой кнопки


def render_menu(menu: List[MenuItem], layout: Layout, blocks: Optional[List[ExtraBlock]] = None) -> None:
    table = Table.grid(padding=(0, 2))
    table.add_column(justify="right", style=f"bold {COLOR_HOT}")
    table.add_column(style=COLOR_TEXT)
    for number, item in enumerate(menu, start=1):
        table.add_row(f"{number}.", item.title)
    content = Align.center(table) if layout.wide else table
    subtitle = f"[{COLOR_DIM}]c — очистить экран[/]"

    def menu_panel(width: int) -> Panel:
        return Panel(
            content,
            title=f"[bold {COLOR_HOT}]ГЛАВНОЕ МЕНЮ[/]",
            subtitle=subtitle,
            border_style=COLOR_SOFT,
            box=PANEL_BOX,
            style=f"on {COLOR_BG}",
            padding=(layout.pad_y, 3),
            width=width,
        )

    if not blocks:
        console.print(Align.center(menu_panel(layout.panel_width)))
        return

    def side_panel(block: ExtraBlock, width: int, height: Optional[int]) -> Panel:
        label = Text.assemble(
            (f"{SYM['play']} ", f"bold {COLOR_HOT}"),
            (block.label, f"bold {COLOR_TEXT}"),
        )
        return Panel(
            Align.center(label, vertical="middle"),
            subtitle=f"[{COLOR_DIM}]{block.key}[/]",
            border_style=COLOR_HOT,
            box=PANEL_BOX,
            style=f"on {COLOR_BG}",
            padding=(0, 1),
            width=width,
            height=height,
        )

    block = blocks[0]
    if layout.wide:
        # кусок меню справа: две панели одной высоты в один ряд
        height = len(menu) + 2 * layout.pad_y + 2
        left_w = layout.panel_width - SIDE_WIDTH - 1
        row = Table.grid(padding=(0, 1))
        row.add_column(width=left_w)
        row.add_column(width=SIDE_WIDTH)
        left = menu_panel(left_w)
        left.height = height
        row.add_row(left, side_panel(block, SIDE_WIDTH, height))
        console.print(Align.center(row))
    else:
        console.print(Align.center(menu_panel(layout.panel_width)))
        console.print(Align.center(side_panel(block, layout.panel_width, 3)))


def render_screen(
    menu: List[MenuItem], animate: bool = False, blocks: Optional[List[ExtraBlock]] = None
) -> None:
    layout = compute_layout()
    cfg, _ = load_config()  # перечитываем при каждой отрисовке
    clear_screen()
    render_logo_block(layout, animate)
    console.print()
    _pause(animate)
    render_info_panel(layout, cfg)
    _pause(animate)
    console.print()
    render_menu(menu, layout, blocks)
    console.print()


def ask_choice() -> str:
    return console.input(
        f"[bold {COLOR_HOT}]{SYM['prompt']}[/] [{COLOR_SOFT}]Выберите пункт:[/] "
    ).strip()


def wait_for_enter() -> None:
    console.print()
    console.input(f"[{COLOR_DIM}]Нажмите Enter, чтобы вернуться в меню…[/]")


def parse_choice(raw: str, menu: List[MenuItem]) -> Optional[MenuItem]:
    """Пункт меню по номеру или None."""
    if raw.isdigit():
        index = int(raw)
        if 1 <= index <= len(menu):
            return menu[index - 1]
    return None


def parse_block(raw: str, blocks: List[ExtraBlock]) -> Optional[ExtraBlock]:
    """Отдельный блок по горячей клавише или None."""
    key = raw.strip().lower()
    for block in blocks:
        if key == block.key.lower():
            return block
    return None


def run(menu: List[MenuItem], blocks: Optional[List[ExtraBlock]] = None) -> None:
    blocks = blocks or []
    first_run = True

    while True:
        try:
            render_screen(menu, animate=first_run, blocks=blocks)
            first_run = False
            raw = ask_choice()

            # пусто или «c» — перерисовываем экран (заодно под новый размер окна)
            if raw == "" or raw.lower() in {"c", "clear", "cls"}:
                continue

            block = parse_block(raw, blocks)
            if block is not None:
                console.print()
                if block.action() is not False:
                    wait_for_enter()
                continue

            item = parse_choice(raw, menu)
            if item is None:
                console.print(
                    f"[bold {COLOR_ERR}]{SYM['error']}[/] [{COLOR_TEXT}]Неверный ввод. "
                    f"Введите число от 1 до {len(menu)}"
                    + "".join(f" или {b.key.upper()}" for b in blocks)
                    + ".[/]"
                )
                wait_for_enter()
                continue

            console.print()
            result = item.action()

            if item.is_exit:
                break

            if result is not False:
                wait_for_enter()

        except KeyboardInterrupt:
            console.print(f"\n[{COLOR_DIM}]Для выхода выберите пункт «Выход».[/]")
            try:
                wait_for_enter()
            except (KeyboardInterrupt, EOFError):
                pass
        except EOFError:
            # ввод закрыт, выходим
            break
        except Exception as exc:  # noqa: BLE001
            console.print(f"[bold {COLOR_ERR}]Ошибка:[/] [{COLOR_TEXT}]{exc}[/]")
            try:
                wait_for_enter()
            except (KeyboardInterrupt, EOFError):
                pass