"""Скрипты сервисов: папка scripts/<код сервиса>/*.py.

Как устроено:
    scripts/
        ya/            <- папка называется кодом сервиса (selected.service в config.json)
            ya.py          <- файл называется именем сервиса (можно несколько файлов)
        tg/
            ...

Каждый скрипт — обычный .py файл с функцией run(numbers, console, session):
    numbers  — заказанные номера (список строк)
    console  — rich Console с общим оформлением
    session  — заказ и SMS на эти номера (components/sms.py: SmsSession)
Старый вариант run(numbers, console) тоже работает, просто без доступа к SMS.
Необязательно: NAME (название в списке) и DESCRIPTION (одна строка описания).
Файлы, имя которых начинается с «_», в список не попадают.
"""

from __future__ import annotations

import importlib.util
import inspect
import re
import traceback
from pathlib import Path
from types import ModuleType
from typing import Any, Iterable, List, Optional, Tuple

TEMPLATE_LIMIT = 15  # для скольких первых разных сервисов создаём шаблоны

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


def find_service_dir(service: str, base: Path = SCRIPTS_DIR) -> Optional[Path]:
    """Папка сервиса или None. Регистр не важен, выход за пределы scripts/ невозможен."""
    service = service.strip()
    if not service or not _SAFE_NAME.match(service) or not base.is_dir():
        return None
    for entry in base.iterdir():
        if entry.is_dir() and entry.name.lower() == service.lower() and not entry.name.startswith("_"):
            return entry
    return None


def list_scripts(folder: Path) -> List[Path]:
    """Python-файлы сервиса по алфавиту, без файлов на «_»."""
    return sorted(
        (p for p in folder.glob("*.py") if p.is_file() and not p.name.startswith("_")),
        key=lambda p: p.name.lower(),
    )


def list_services(base: Path = SCRIPTS_DIR) -> List[Path]:
    """Все созданные сервисы: подпапки scripts/, кроме начинающихся с «_»."""
    if not base.is_dir():
        return []
    return sorted(
        (p for p in base.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))),
        key=lambda p: p.name.lower(),
    )


_TEMPLATE = '''"""Скрипт сервиса {code}. Шаблон создан автоматически — впишите свою логику в run()."""

NAME = {name}
DESCRIPTION = "Шаблон: выводит полученные номера и ждёт SMS на них"


def run(numbers, console, session):
    """numbers — номера заказа (строки), console — rich Console, session — заказ и SMS.

    session.sms()                  {{номер: [Sms, ...]}} — что пришло к этому моменту
    session.watch()                генератор: каждое новое SMS, пока не придёт на все номера
    session.wait_sms(phone, 120)   первое SMS на номер или None, если не дождались
    session.seconds_left           сколько секунд ещё живут номера
    session.order_id / .service / .country / .operator — параметры заказа
    У Sms есть поля phone, text и code (код из SMS, если сервис его выделил).
    """
    console.print(f"Получено номеров: {{len(numbers)}}")
    for phone in numbers:
        console.print(phone, markup=False)

    console.print("Жду SMS, Ctrl+C — остановить.", markup=False)
    with console.status("Жду SMS…"):
        for sms in session.watch():
            console.print(f"{{sms.phone}}: {{sms.code or sms.text}}", markup=False)
    console.print("Ожидание SMS закончено.", markup=False)
'''


def _folder_name(code: str) -> Optional[str]:
    """Безопасное имя папки из кода сервиса или None, если подходящего имени не выйдет."""
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", str(code).strip())
    if not name or name.startswith(("_", ".")) or set(name) <= {"."}:
        return None
    return name


def create_templates(
    pairs: Iterable[Any], limit: int = TEMPLATE_LIMIT, base: Path = SCRIPTS_DIR
) -> Tuple[List[str], List[str]]:
    """Создаёт scripts/<код сервиса>/<код сервиса>.py для первых `limit` разных сервисов.

    Список идёт в порядке сортировки таблицы, повторы сервиса (другая страна/оператор)
    пропускаются, пока не наберётся `limit` разных сервисов. Уже существующие папки
    входят в эти `limit`, но не перезаписываются (любая папка, даже пустая).
    Возвращает (созданные, уже существовавшие) — списки кодов сервисов.
    """
    created: List[str] = []
    existed: List[str] = []
    seen = set()

    for pair in pairs:
        if len(seen) >= limit:
            break
        code = str(getattr(pair, "service_code", "")).strip()
        folder_name = _folder_name(code)
        if folder_name is None or folder_name.lower() in seen:
            continue
        seen.add(folder_name.lower())

        if find_service_dir(folder_name, base) is not None:
            existed.append(folder_name)
            continue

        folder = base / folder_name
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / f"{folder_name}.py"
        if not file.exists():
            title = str(getattr(pair, "service", "") or folder_name)
            file.write_text(_TEMPLATE.format(code=folder_name, name=repr(title)), encoding="utf-8")
        created.append(folder_name)

    return created, existed


def ask_service(console: Any, default: str = "") -> Optional[str]:
    """Спрашивает при запуске, какой сервис использовать (из папок scripts/).

    Принимает номер из списка или код сервиса. Enter — сервис из config.json (selected.service),
    а если он не задан и сервис всего один — этот единственный.
    Возвращает код сервиса, а если сервисов в scripts/ нет — default.
    """
    from rich import box
    from rich.markup import escape
    from rich.table import Table

    hot, soft, dim, text, err = "#ff1493", "#ffb6c1", "#6b6b7b", "#e8e8ee", "#ff4d6d"

    services = list_services()
    if not services:
        return default

    default_dir = find_service_dir(default) if default else None
    if default_dir is None and len(services) == 1:
        default_dir = services[0]

    table = Table(box=box.SIMPLE_HEAD, header_style=f"bold {hot}", border_style=dim)
    table.add_column("#", justify="right", style=dim)
    table.add_column("Сервис", style=text)
    table.add_column("Скриптов", justify="right", style=dim)
    for index, folder in enumerate(services, start=1):
        table.add_row(str(index), escape(folder.name), str(len(list_scripts(folder))))
    console.print(f"[bold {hot}]Доступные сервисы[/]")
    console.print(table)

    hint = f"Enter = {escape(default_dir.name)}" if default_dir else "номер или код"
    while True:
        raw = console.input(f"[bold {hot}]❯[/] [{soft}]Сервис [{dim}]({hint})[/]:[/] ").strip()
        if not raw:
            if default_dir:
                return default_dir.name
            console.print(f"[bold {err}]✖[/] [{text}]Выберите сервис из списка.[/]")
            continue
        if raw.isdigit() and 1 <= int(raw) <= len(services):
            return services[int(raw) - 1].name
        found = find_service_dir(raw)
        if found:
            return found.name
        console.print(f"[bold {err}]✖[/] [{text}]Нет такого сервиса. Введите число от 1 до {len(services)} или код сервиса.[/]")


def load_script(path: Path) -> ModuleType:
    """Загружает файл как модуль (каждый раз заново, чтобы правки подхватывались без перезапуска)."""
    spec = importlib.util.spec_from_file_location(f"jenny_service_{path.parent.name}_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"не удалось загрузить {path.name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def describe(path: Path) -> Tuple[str, str]:
    """(название, описание) для списка. Если файл не импортируется — берём имя файла."""
    try:
        module = load_script(path)
    except Exception:  # noqa: BLE001
        return path.stem, "не загружается"
    return str(getattr(module, "NAME", path.stem)), str(getattr(module, "DESCRIPTION", ""))


def _accepts_session(func: Any) -> bool:
    """Умеет ли run() принять третий аргумент (session). Старые run(numbers, console) — нет."""
    try:
        params = inspect.signature(func).parameters.values()
    except (TypeError, ValueError):
        return False
    positional = 0
    for param in params:
        if param.kind is param.VAR_POSITIONAL:
            return True
        if param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD):
            positional += 1
    return positional >= 3


def run_service_scripts(console: Any, service: str, numbers: List[str], session: Any = None) -> None:
    """Показывает скрипты сервиса и запускает выбранный. Enter или 0 — выход.

    session — SmsSession заказа (components/sms.py), передаётся скрипту третьим аргументом.
    """
    from rich import box
    from rich.markup import escape
    from rich.table import Table

    hot, soft, dim, text, ok, err = "#ff1493", "#ffb6c1", "#6b6b7b", "#e8e8ee", "#7bed9f", "#ff4d6d"

    folder = find_service_dir(service)
    scripts = list_scripts(folder) if folder else []
    if not scripts:
        where = f"scripts/{service}" if service else "scripts/<сервис>"
        console.print(f"[{dim}]Скриптов для сервиса «{escape(service or '—')}» нет. Положите .py файлы в {escape(where)}.[/]")
        return

    while True:
        table = Table(box=box.SIMPLE_HEAD, header_style=f"bold {hot}", border_style=dim)
        table.add_column("#", justify="right", style=dim)
        table.add_column("Скрипт", style=text)
        table.add_column("Описание", style=dim)
        for index, path in enumerate(scripts, start=1):
            name, description = describe(path)
            table.add_row(str(index), escape(name), escape(description))
        console.print(f"[bold {hot}]Скрипты сервиса[/] [{soft}]{escape(folder.name)}[/]")  # type: ignore[union-attr]
        console.print(table)

        raw = console.input(f"[bold {hot}]❯[/] [{soft}]Номер скрипта [{dim}](Enter — выход)[/]:[/] ").strip()
        if raw in ("", "0"):
            return
        if not raw.isdigit() or not 1 <= int(raw) <= len(scripts):
            console.print(f"[bold {err}]✖[/] [{text}]Введите число от 1 до {len(scripts)}.[/]")
            continue

        path = scripts[int(raw) - 1]
        try:
            module = load_script(path)
            run = getattr(module, "run", None)
            if not callable(run):
                console.print(f"[bold {err}]✖[/] [{text}]В {escape(path.name)} нет функции run(numbers, console, session).[/]")
                continue
            if _accepts_session(run):
                run(list(numbers), console, session)
            else:
                run(list(numbers), console)
            console.print(f"[bold {ok}]▶[/] [{text}]{escape(path.name)} завершён.[/]")
        except KeyboardInterrupt:
            console.print(f"\n[{dim}]Прервано.[/]")
        except Exception as exc:  # noqa: BLE001
            console.print(f"[bold {err}]✖[/] [{text}]Ошибка в {escape(path.name)}: {escape(str(exc))}[/]")
            console.print(f"[{dim}]{escape(traceback.format_exc(limit=-3).strip())}[/]")
