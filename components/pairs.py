"""Актуальные связки: запрос к панели, таблица, выбор связки."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple, Union

from rich.align import Align
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from components.service_scripts import TEMPLATE_LIMIT, create_templates
from components.interface import (
    COLOR_BG,
    COLOR_SOFT,
    COLOR_HOT,
    COLOR_TEXT,
    COLOR_DIM,
    COLOR_OK,
    COLOR_ERR,
    CONFIG_PATH,
    console,
    load_config,
    ConfigError,
    update_config,
    print_error,
    clear_screen,
    SYM,
    TABLE_BOX,
)


class ApiError(Exception):
    """Ошибка обращения к API панели."""


@dataclass
class Pair:
    """Одна связка: сервис + страна + оператор."""

    service: str                # как в панели (ChatGPT)
    service_code: str           # код сервиса (dr)
    country: str
    country_id: str             # ID страны (Казахстан = 2)
    operator: str
    last: float                 # «Сейчас %»
    avg: float                  # среднее за период
    peak: float                 # пик %
    issued: Optional[float]     # выдано за 24 ч
    reward: Optional[float]
    income1k: Optional[float]


def api_get(api: Dict[str, object], params: dict, retries: int = 3) -> dict:
    """GET к API панели, при ошибках повторяет."""
    url = f"{api['url']}?{urllib.parse.urlencode(params)}"
    headers = {"User-Agent": "jenny/1.0"}
    if api["token"]:
        headers["X-Token"] = str(api["token"])

    last_error = "неизвестная ошибка"
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=int(api["timeout"])) as response:  # type: ignore[call-overload]
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
            if exc.code < 500:
                break
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = str(exc)
        if attempt < retries - 1:
            time.sleep(2 * (attempt + 1))
    raise ApiError(last_error)


def _to_float(value: object) -> float:
    try:
        return float(value or 0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def _to_optional(value: object) -> Optional[float]:
    try:
        return None if value is None else float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def fetch_current_pairs(
    cfg: Dict[str, Dict[str, object]], on_progress: Callable[[str], None]
) -> Tuple[List[Pair], dict]:
    """Собирает связки с доставкой > 0 с учётом фильтров из конфига."""
    api = cfg["api"]
    service_filter = {str(x).lower() for x in cfg["filters"]["services"]}  # type: ignore[union-attr]
    country_filter = {str(x).lower() for x in cfg["filters"]["countries"]}  # type: ignore[union-attr]
    min_delivery = float(cfg["filters"]["min_delivery"])  # type: ignore[arg-type]

    first = api_get(api, {"action": "summary", "hours": api["hours"]})

    service_names = first.get("service_names") or {}
    country_names = first.get("country_names") or {}
    stats = first.get("svc_stats") or {}
    first_service = first.get("service")
    all_services = first.get("services") or []

    def service_ok(svc: str) -> bool:
        return (
            not service_filter
            or svc.lower() in service_filter
            or str(service_names.get(svc, "")).lower() in service_filter
        )

    # без фильтра пропускаем сервисы без доставки, чтобы не делать лишних запросов;
    # если сервис задан в конфиге — берём его всегда
    targets = [
        svc for svc in all_services
        if service_ok(svc)
        and (service_filter or not stats or (stats.get(svc) or {}).get("pos", 1) > 0)
    ]

    # то, чего нет в панели (опечатки в конфиге), покажем потом
    known_services = {str(s).lower() for s in all_services} | {str(n).lower() for n in service_names.values()}
    known_countries = {str(k).lower() for k in country_names} | {str(n).lower() for n in country_names.values()}
    unknown = {
        "services": [
            str(x) for x in cfg["filters"]["services"]  # type: ignore[union-attr]
            if known_services and str(x).lower() not in known_services
        ],
        "countries": [
            str(x) for x in cfg["filters"]["countries"]  # type: ignore[union-attr]
            if known_countries and str(x).lower() not in known_countries
        ],
    }

    pairs: List[Pair] = []
    failed: List[str] = []
    details: List[dict] = []
    all_countries: Dict[str, str] = {}  # все страны из ответа панели
    for row in first.get("rows") or []:
        cid = str(row.get("country"))
        all_countries[cid] = country_names.get(cid, f"#{cid}")

    for index, svc in enumerate(targets, start=1):
        name = service_names.get(svc, svc)
        on_progress(f"Загрузка: {name} ({index}/{len(targets)})")
        try:
            data = first if svc == first_service else api_get(
                api, {"action": "summary", "service": svc, "hours": api["hours"]}
            )
        except ApiError:
            failed.append(name)
            continue

        rows = data.get("rows") or []
        detail = {"service": f"{name} ({svc})", "total": len(rows), "in_country": 0, "with_delivery": 0}

        for row in rows:
            country_id = row.get("country")
            country = country_names.get(str(country_id), f"#{country_id}")
            all_countries[str(country_id)] = country
            if (
                country_filter
                and str(country_id).lower() not in country_filter
                and country.lower() not in country_filter
            ):
                continue
            detail["in_country"] += 1

            # как на сайте: «с доставкой» = среднее больше нуля
            avg = _to_float(row.get("avg_rate"))
            if avg <= 0 or avg < min_delivery:
                continue
            detail["with_delivery"] += 1

            pairs.append(
                Pair(
                    service=name,
                    service_code=svc,
                    country=country,
                    country_id=str(country_id),
                    operator=str(row.get("operator", SYM["dash"])),
                    last=_to_float(row.get("last_rate")),
                    avg=avg,
                    peak=_to_float(row.get("max_rate")),
                    issued=_to_optional(row.get("issued24h")),
                    reward=_to_optional(row.get("reward")),
                    income1k=_to_optional(row.get("income1k")),
                )
            )
        details.append(detail)

    pairs.sort(key=lambda p: (-p.avg, -p.last))  # как на сайте
    meta = {
        "now": first.get("now"),
        "last_run": first.get("last_run"),
        "checked": len(targets),
        "failed": failed,
        "unknown": unknown,
        "details": details,
        "countries": all_countries,
    }
    return pairs, meta


def _rate_color(rate: float) -> str:
    if rate >= 50:
        return COLOR_OK
    if rate >= 20:
        return "#ffd166"
    return COLOR_ERR


def _age_text(meta: dict) -> str:
    now, last_run = meta.get("now"), meta.get("last_run")
    if not isinstance(now, (int, float)) or not isinstance(last_run, (int, float)):
        return SYM["dash"]
    seconds = max(0, int(now - last_run))
    if seconds < 90:
        return f"{seconds} с назад"
    if seconds < 5400:
        return f"{seconds // 60} мин назад"
    return f"{seconds // 3600} ч назад"


def _fmt(value: Optional[float], spec: str) -> str:
    return SYM["dash"] if value is None else format(value, spec)


def _filter_note(cfg: Dict[str, Dict[str, object]]) -> str:
    """Какие фильтры включены."""
    filters = cfg["filters"]
    parts = []
    if filters["countries"]:
        parts.append("страны: " + ", ".join(map(str, filters["countries"])))  # type: ignore[call-overload]
    if filters["services"]:
        parts.append("сервисы: " + ", ".join(map(str, filters["services"])))  # type: ignore[call-overload]
    if float(filters["min_delivery"]) > 0:  # type: ignore[arg-type]
        parts.append(f"доставка от {float(filters['min_delivery']):g}%")  # type: ignore[arg-type]
    return "Фильтр — " + "; ".join(parts) if parts else ""


def sort_pairs(pairs: List[Pair], mode: str) -> List[Pair]:
    """Сортирует по доставке или по награде (при равенстве — по доставке)."""
    if mode == "reward":
        return sorted(
            pairs,
            key=lambda p: (-(p.reward if p.reward is not None else -1.0), -p.avg, -p.last),
        )
    return sorted(pairs, key=lambda p: (-p.avg, -p.last))


RESET = "reset"  # choose_pair вернул это, если выбор сброшен: остаёмся в таблице


def make_templates(ordered: List[Pair]) -> None:
    """Пункт «создать шаблон»: scripts/<сервис>/ для первых 15 разных сервисов, только если папки нет."""
    try:
        created, existed = create_templates(ordered, TEMPLATE_LIMIT)
    except OSError as exc:
        console.print(f"[bold {COLOR_ERR}]{SYM['error']}[/] [{COLOR_TEXT}]Не удалось создать шаблоны: {escape(str(exc))}[/]")
        return
    if created:
        console.print(
            f"[bold {COLOR_OK}]Созданы шаблоны ({len(created)}):[/] [{COLOR_TEXT}]{escape(', '.join(created))}[/]"
        )
    else:
        console.print(f"[{COLOR_TEXT}]Новых шаблонов нет — все папки уже созданы.[/]")
    if existed:
        console.print(f"[{COLOR_DIM}]Уже были ({len(existed)}): {escape(', '.join(existed))}[/]")


def choose_pair(shown: List[Pair], sort_key: str, ordered: Optional[List[Pair]] = None) -> Union[str, bool, None]:
    """Выбор связки из таблицы, запись в config.json (раздел selected).

    Команды: d — по доставке, r — по награде, 0 — сбросить выбор, t — создать шаблоны скриптов.
    Возвращает "delivery"/"reward", если сменили сортировку;
    RESET — выбор сброшен (остаёмся в таблице, чтобы сразу выбрать новую связку);
    False — паузу не делаем, None — делаем.
    """
    down = SYM["down"]
    by_delivery = f"d — по доставке{' ' + down if sort_key == 'delivery' else ''}"
    by_reward = f"r — по награде{' ' + down if sort_key == 'reward' else ''}"
    sep = f" {SYM['sep']} "
    console.print()
    console.print(
        Align.center(Text(sep.join([by_delivery, by_reward, "0 — сбросить выбор", f"t — создать шаблон (первые {TEMPLATE_LIMIT} сервисов)", "Enter — назад"]), style=COLOR_DIM))
    )
    prompt = (
        f"[bold {COLOR_HOT}]{SYM['prompt']}[/] [{COLOR_SOFT}]Номер связки для записи в конфиг:[/] "
    )
    while True:
        try:
            raw = console.input(prompt).strip()
        except (KeyboardInterrupt, EOFError):
            return False

        if raw == "":
            return False

        if raw.lower() == "t":
            make_templates(ordered if ordered is not None else shown)
            continue

        if raw.lower() in ("d", "r"):
            target = "delivery" if raw.lower() == "d" else "reward"
            if target == sort_key:
                console.print(f"[{COLOR_DIM}]Таблица уже отсортирована так.[/]")
                continue
            return target

        if raw == "0":
            changes: Dict[Tuple[str, str], object] = {
                ("selected", "service"): "",
                ("selected", "country"): "",
                ("selected", "country_name"): "",
                ("selected", "operator"): "",
            }
            done = f"[{COLOR_TEXT}]Выбор сброшен.[/]"
        elif raw.isdigit() and 1 <= int(raw) <= len(shown):
            pair = shown[int(raw) - 1]
            changes = {
                ("selected", "service"): pair.service_code,
                ("selected", "country"): pair.country_id,
                ("selected", "country_name"): pair.country,
                ("selected", "operator"): pair.operator,
            }
            done = (
                f"[bold {COLOR_OK}]Записано в {CONFIG_PATH.name}:[/] "
                f"[{COLOR_TEXT}]сервис [bold]{escape(pair.service_code)}[/] ({escape(pair.service)}), "
                f"страна [bold]{escape(pair.country_id)}[/] ({escape(pair.country)}), "
                f"оператор [bold]{escape(pair.operator)}[/][/]"
            )
        else:
            console.print(
                f"[bold {COLOR_ERR}]{SYM['error']}[/] [{COLOR_TEXT}]Введите число от 1 до {len(shown)}, "
                f"d, r, t, 0 или Enter.[/]"
            )
            continue

        try:
            update_config(changes)
        except ConfigError as exc:
            console.print(f"[bold {COLOR_ERR}]{SYM['error']}[/] [{COLOR_TEXT}]{escape(str(exc))}[/]")
            return None
        console.print(done)

        return RESET if raw == "0" else None


def print_summary(cfg: Dict[str, Dict[str, object]], pairs: List[Pair], meta: dict) -> None:
    """Строка над таблицей: сколько связок, период, фильтры, ошибки."""
    sep = f" {SYM['sep']} "
    summary = sep.join(
        [
            f"Связок с доставкой: {len(pairs)}",
            f"период: {cfg['api']['hours']} ч",
            f"сервисов проверено: {meta['checked']}",
            f"обновлено {_age_text(meta)}",
        ]
    )
    console.print(Align.center(Text(summary, style=COLOR_SOFT)))

    note = _filter_note(cfg)
    if note:
        console.print(Align.center(Text(note, style=COLOR_DIM)))
    if meta["unknown"]["services"]:
        console.print(
            Align.center(Text(f"В конфиге нет таких сервисов: {', '.join(meta['unknown']['services'])}", style=COLOR_ERR))
        )
    if meta["unknown"]["countries"]:
        console.print(
            Align.center(Text(f"В конфиге нет таких стран: {', '.join(meta['unknown']['countries'])}", style=COLOR_ERR))
        )
    if meta["failed"]:
        console.print(
            Align.center(Text(f"Не загрузились: {', '.join(meta['failed'])}", style=COLOR_ERR))
        )
    console.print()


def print_pairs_table(cfg: Dict[str, Dict[str, object]], ordered: List[Pair], sort_key: str) -> List[Pair]:
    """Печатает таблицу, возвращает показанные строки."""
    width, height = console.size
    show_last = width >= 60
    show_peak = width >= 80
    show_money = width >= 100
    show_reward = show_money or sort_key == "reward"  # сортируем по награде — колонка нужна всегда
    limit = min(int(cfg["display"]["max_rows"]), max(5, height - 15))  # type: ignore[call-overload]
    down = f" {SYM['down']}"
    title_mode = "ПО НАГРАДЕ" if sort_key == "reward" else "ПО ДОСТАВКЕ"

    table = Table(
        box=TABLE_BOX,
        border_style=COLOR_SOFT,
        header_style=f"bold {COLOR_HOT}",
        style=f"on {COLOR_BG}",
        title=f"[bold {COLOR_HOT}]СВЯЗКИ {title_mode}[/] [{COLOR_DIM}](среднее за {cfg['api']['hours']} ч)[/]",
        padding=(0, 1),
    )
    table.add_column("#", justify="right", style=COLOR_DIM, no_wrap=True)
    table.add_column("Код", style=COLOR_SOFT, no_wrap=True)
    table.add_column("Сервис", style=COLOR_TEXT, overflow="ellipsis", no_wrap=True)
    table.add_column("ID", justify="right", style=COLOR_SOFT, no_wrap=True)
    table.add_column("Страна", style=COLOR_TEXT, overflow="ellipsis", no_wrap=True)
    table.add_column("Опер.", justify="right", style=COLOR_DIM, no_wrap=True)
    table.add_column("Среднее" + (down if sort_key == "delivery" else ""), justify="right", no_wrap=True)
    if show_last:
        table.add_column("Сейчас", justify="right", no_wrap=True)
    if show_peak:
        table.add_column("Пик", justify="right", style=COLOR_DIM, no_wrap=True)
        table.add_column("Выдано 24ч", justify="right", style=COLOR_DIM, no_wrap=True)
    if show_reward:
        table.add_column("Награда" + (down if sort_key == "reward" else ""), justify="right", style=COLOR_DIM, no_wrap=True)
    if show_money:
        table.add_column("Доход/1k", justify="right", style=COLOR_DIM, no_wrap=True)

    selected = cfg["selected"]
    shown = ordered[:limit]
    for number, pair in enumerate(shown, start=1):
        is_selected = (
            bool(selected["service"])
            and pair.service_code == selected["service"]
            and pair.country_id == selected["country"]
            and (not selected["operator"] or pair.operator == selected["operator"])
        )
        cells: List[object] = [
            str(number),
            Text(pair.service_code),
            Text(f"{SYM['dot']} {pair.service}" if is_selected else pair.service,
                 style=f"bold {COLOR_HOT}" if is_selected else ""),
            Text(pair.country_id),
            Text(pair.country),
            Text(pair.operator),
            f"[bold {_rate_color(pair.avg)}]{pair.avg:.1f}%[/]",
        ]
        if show_last:
            cells.append(
                f"[{_rate_color(pair.last)}]{pair.last:.1f}%[/]" if pair.last > 0 else f"[{COLOR_DIM}]0%[/]"
            )
        if show_peak:
            cells.append(f"{pair.peak:.1f}%")
            cells.append(_fmt(pair.issued, ",.0f").replace(",", " "))
        if show_reward:
            cells.append(_fmt(pair.reward, "g"))
        if show_money:
            cells.append(_fmt(pair.income1k, ".2f"))
        table.add_row(*cells)

    console.print(Align.center(table))
    if len(ordered) > limit:
        console.print(Align.center(Text(f"… и ещё {len(ordered) - limit}", style=COLOR_DIM)))
    return shown


def show_current_pairs() -> Optional[bool]:
    """Пункт меню «Актуальные связки»."""
    cfg, warnings = load_config()  # читаем заново при каждом запуске
    for warning in warnings:
        console.print(f"[{COLOR_ERR}]{escape(warning)}[/]")

    try:
        with console.status(
            f"[{COLOR_SOFT}]Запрос к панели (первый запрос может идти долго)…[/]",
            spinner="dots",
            spinner_style=COLOR_HOT,
        ) as status:
            pairs, meta = fetch_current_pairs(
                cfg, lambda text: status.update(Text(text, style=COLOR_SOFT))
            )
    except ApiError as exc:
        print_error(f"Не удалось получить данные: {exc}")
        return None
    except KeyboardInterrupt:
        console.print(f"[{COLOR_DIM}]Запрос прерван.[/]")
        return None

    print_summary(cfg, pairs, meta)

    if not pairs:
        console.print(f"[{COLOR_TEXT}]Подходящих связок нет.[/]")
        if meta["details"]:
            console.print(f"[{COLOR_DIM}]Что вернула панель (за {cfg['api']['hours']} ч):[/]")
            for detail in meta["details"][:8]:
                console.print(
                    f"[{COLOR_DIM}]  {escape(detail['service'])}: всего связок {detail['total']}, "
                    f"под фильтр страны {detail['in_country']}, с доставкой {detail['with_delivery']}[/]"
                )
        elif meta["checked"] == 0:
            console.print(f"[{COLOR_DIM}]Ни один сервис не подошёл под фильтр.[/]")
        if _filter_note(cfg):
            console.print(f"[{COLOR_DIM}]Фильтр задан в {CONFIG_PATH.name} (раздел filters) — проверьте его.[/]")
        return None

    sort_key = str(cfg["display"]["sort"])
    while True:
        ordered = sort_pairs(pairs, sort_key)
        shown = print_pairs_table(cfg, ordered, sort_key)
        result = choose_pair(shown, sort_key, ordered)
        if result == RESET:
            # выбор сброшен: перечитываем конфиг и перерисовываем таблицу без повторного запроса к панели
            cfg, _ = load_config()
            cfg["display"]["sort"] = sort_key
            clear_screen()
            print_summary(cfg, pairs, meta)
            console.print(f"[{COLOR_TEXT}]Выбор сброшен. Выберите новую связку.[/]")
            console.print()
            continue
        if not isinstance(result, str):
            return result

        # сортировку сменили: сохраняем и перерисовываем из уже загруженных данных
        sort_key = result
        try:
            update_config({("display", "sort"): sort_key})
        except ConfigError as exc:
            print_error(str(exc))
        cfg["display"]["sort"] = sort_key
        clear_screen()
        print_summary(cfg, pairs, meta)