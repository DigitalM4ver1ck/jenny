"""Скрипт для запуска получения номеров через unified скрипт."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

# Добавляем путь к корню проекта, чтобы можно было импортировать jenny_unified
# Если скрипт запускается как модуль, путь может отличаться, поэтому используем абсолютный путь
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from jenny_unified import fetch_numbers  # noqa: E402


def run_script() -> Optional[bool]:
    """Запуск получения номеров через unified скрипт."""
    try:
        fetch_numbers()
    except (KeyboardInterrupt, EOFError):
        print()
        return None
    except Exception as exc:  # noqa: BLE001
        print(f"Ошибка при выполнении скрипта: {exc}")
        return None
    return None