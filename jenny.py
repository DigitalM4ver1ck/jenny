#!/usr/bin/env python3
"""JENNY: консольная утилита. Запуск: python jenny.py"""

from __future__ import annotations

import importlib
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple


def _prepare_stdio() -> None:
    """Переключаем вывод в UTF-8, иначе в cmd ломаются символы."""
    for stream in (sys.stdout, sys.stderr):
        try:
            encoding = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
            if encoding != "utf8":
                stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass


_prepare_stdio()

# Тут rich ещё не импортирован, поэтому только стандартная библиотека.

MIN_PYTHON = (3, 10)
REQUIREMENTS_PATH = Path(__file__).resolve().parent / "requirements.txt"
DEFAULT_REQUIREMENTS = (
    "# Зависимости JENNY (нужен Python 3.10+)\n"
    "rich>=13.0.0\n"
)
_REQ_RE = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[A-Za-z0-9_,.-]+\])?\s*(?:(>=|<=|==|!=|~=|>|<)\s*([0-9][0-9A-Za-z.]*))?"
)


def _version_tuple(text: str) -> Tuple[int, ...]:
    match = re.match(r"\d+(?:\.\d+)*", text.strip())
    return tuple(int(part) for part in match.group(0).split(".")) if match else ()


def _satisfies(installed: str, op: str, wanted: str) -> bool:
    have, need = _version_tuple(installed), _version_tuple(wanted)
    size = max(len(have), len(need))
    have += (0,) * (size - len(have))
    need += (0,) * (size - len(need))
    return {
        ">=": have >= need, "~=": have >= need, ">": have > need,
        "<=": have <= need, "<": have < need,
        "==": have == need, "!=": have != need,
    }[op]


def _read_requirements() -> List[Tuple[str, str, str, str]]:
    """Читает requirements.txt, если его нет — создаёт.

    Возвращает (строка, имя пакета, оператор, версия)."""
    text = DEFAULT_REQUIREMENTS
    if REQUIREMENTS_PATH.exists():
        try:
            text = REQUIREMENTS_PATH.read_text(encoding="utf-8-sig")
        except OSError:
            pass
    else:
        try:
            REQUIREMENTS_PATH.write_text(DEFAULT_REQUIREMENTS, encoding="utf-8")
        except OSError:
            pass

    result = []
    for line in text.splitlines():
        if "опционально" in line.lower():
            continue
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        match = _REQ_RE.match(line)
        if match:
            result.append((line, match.group(1), match.group(2) or "", match.group(3) or ""))
    return result


def _find_problems(requirements: List[Tuple[str, str, str, str]]) -> List[Tuple[str, str]]:
    """Что не установлено или слишком старое: (требование, причина)."""
    from importlib import metadata

    problems = []
    for spec, name, op, wanted in requirements:
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            problems.append((spec, "не установлена"))
            continue
        if op and not _satisfies(installed, op, wanted):
            problems.append((spec, f"установлена {installed}, нужна {op}{wanted}"))
    return problems


def ensure_dependencies() -> None:
    """Проверяет Python и пакеты, при необходимости ставит через pip."""
    if sys.version_info < MIN_PYTHON:
        print(
            f"Нужен Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} или новее, "
            f"сейчас {sys.version.split()[0]}."
        )
        sys.exit(1)

    problems = _find_problems(_read_requirements())
    if not problems:
        return

    print("Проверка зависимостей JENNY:")
    for spec, reason in problems:
        print(f"  - {spec}: {reason}")

    try:
        answer = input("Установить сейчас через pip? [Y/n]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        answer = "n"
    if answer not in ("", "y", "yes", "д", "да"):
        print(f"Установите вручную: {sys.executable} -m pip install -r {REQUIREMENTS_PATH.name}")
        sys.exit(1)

    try:
        code = subprocess.call([sys.executable, "-m", "pip", "install", *[spec for spec, _ in problems]])
    except OSError as exc:
        print(f"Не удалось запустить pip: {exc}")
        sys.exit(1)
    if code != 0:
        print(f"pip завершился с ошибкой (код {code}).")
        print(
            "Если система запрещает установку в общее окружение, создайте виртуальное: "
            "python -m venv .venv, активируйте его и запустите JENNY снова."
        )
        sys.exit(1)

    importlib.invalidate_caches()
    print("Зависимости установлены.\n")


ensure_dependencies()

try:
    import rich  # noqa: F401
except ImportError:
    print("Не удалось импортировать rich. Установите зависимости: pip install -r requirements.txt")
    sys.exit(1)

from components.interface import (  # noqa: E402
    COLOR_DIM,
    COLOR_ERR,
    COLOR_HOT,
    COLOR_SOFT,
    COLOR_TEXT,
    NOT_IMPLEMENTED_MSG,
    ExtraBlock,
    SYM,
    MenuItem,
    console,
    load_config,
    print_error,
    run,
)
from components.pairs import show_current_pairs  # noqa: E402
from components.numbers import order_numbers  # noqa: E402
from components.proxy import connect_proxy  # noqa: E402
from components.script import run_script  # noqa: E402


def check_environment() -> None:
    """Читает config.json (если его нет — создаётся) и показывает замечания к нему."""
    _, problems = load_config()

    if not problems:
        return
    console.print(f"[bold {COLOR_HOT}]Проверка перед запуском:[/]")
    for problem in problems:
        print_error(problem)
    try:
        console.input(f"[{COLOR_DIM}]Нажмите Enter, чтобы открыть меню…[/]")
    except (KeyboardInterrupt, EOFError):
        console.print()


def not_implemented() -> None:
    console.print(f"[bold {COLOR_ERR}]{SYM['error']}[/] [{COLOR_TEXT}]{NOT_IMPLEMENTED_MSG}[/]")


def exit_action() -> None:
    console.print(f"[{COLOR_SOFT}]До встречи![/]")


def build_menu() -> List[MenuItem]:
    """Пункты меню. Новый пункт добавлять сюда."""
    return [
        MenuItem("Актуальные связки", show_current_pairs),
        MenuItem("Получение номеров", order_numbers),
        MenuItem("Прокси", connect_proxy),
        MenuItem("Настройки", not_implemented),
        MenuItem("Выход", exit_action, is_exit=True),
    ]


def build_blocks() -> List[ExtraBlock]:
    """Кнопки-блоки справа от меню (не пункты меню). Пока отображается первый."""
    return [
        ExtraBlock("s", "Запуск", run_script),
    ]


def main() -> None:
    check_environment()
    run(build_menu(), build_blocks())


if __name__ == "__main__":
    main()