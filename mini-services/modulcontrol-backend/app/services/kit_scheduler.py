"""Автоматическое создание полного recovery-kit по расписанию — PERSISTENCE R2, Этап 3 (§5.2-5.3).

Подключается к СУЩЕСТВУЮЩЕМУ ежедневному механизму воркера (daily maintenance,
app/workers/scheduler.py → maintenance_service.run_daily_maintenance) — внешние
crontab/демоны не создаются (ограничение платформы).

Гарантии (ТЗ §5.2):
  - не более одного УСПЕШНОГО автоматического комплекта в сутки UTC (state-файл
    на durable-носителе переживает рестарты; дата сравнивается по UTC);
  - не запускать тяжёлую сборку при каждом рестарте: после старта состояние
    читается с durable-носителя, свежий kit за сегодня = no-op;
  - защита от параллельных сборок: flock на state-каталоге + повторная проверка
    state ПОСЛЕ захвата блокировки (double-check);
  - контролируемая ретрай-политика провалов: не чаще KIT_RETRY_COOLDOWN_MIN
    минут и не более KIT_MAX_ATTEMPTS_PER_DAY попыток в сутки — без бесконечного
    цикла;
  - тяжёлая сборка выполняется ВНЕ event loop (asyncio.to_thread на стороне
    scheduler; сам метод синхронный и потокобезопасен);
  - завершение обычного DB-only backup НЕ считается успехом полного kit —
    статусы раздельны (BACKUP_OK ≠ KIT_OK);
  - время, идентификатор запуска, итоговый статус и причина отказа сохраняются
    в state-файле.

Состояние: <kit_auto_dir>/.auto-kit-state.json (durable: /home/sync/...). При
недоступности durable-носителя сборка ОТКАЗЫВАЕТСЯ со статусом
KIT_DEGRADED/DURABLE_OFFSITE_UNAVAILABLE — автоматические kit не строятся на
эфемерных каталогах (ложная устойчивость запрещена ТЗ Этапа 2).

Статусы (§5.3): KIT_OK / KIT_STALE / KIT_FAILED (DEGRADED) / KIT_DISABLED /
DURABLE_OFFSITE_UNAVAILABLE. Возраст kit: свежий — не старше KIT_FRESH_HOURS,
STALE — старше KIT_STALE_AFTER_HOURS (по умолчанию 48ч).
"""
from __future__ import annotations

import fcntl
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

STATUS_KIT_OK = "KIT_OK"
STATUS_KIT_STALE = "KIT_STALE"
STATUS_KIT_FAILED = "KIT_FAILED"
STATUS_KIT_DISABLED = "KIT_DISABLED"
STATUS_DURABLE_UNAVAILABLE = "DURABLE_OFFSITE_UNAVAILABLE"

# Политика частоты (ТЗ §5.2)
KIT_MAX_ONE_SUCCESS_PER_UTC_DAY = True
KIT_RETRY_COOLDOWN_MIN = 60      # повтор после провала — не чаще раза в час
KIT_MAX_ATTEMPTS_PER_DAY = 3     # и не более 3 попыток в сутки
KIT_STALE_AFTER_HOURS = 48.0     #kit старше этого = KIT_STALE (health DEGRADED)

STATE_FILE = ".auto-kit-state.json"
LOCK_FILE = ".auto-kit.lock"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def default_auto_dir(offsite_path: str | Path) -> Path:
    """Каталог автоматических поколений: <durable offsite>/kits/auto."""
    return Path(offsite_path) / "kits" / "auto"


def load_state(auto_dir: Path) -> dict:
    """Чтение durable-состояния (отсутствует → пустое; битое → помечено corrupt)."""
    state_path = auto_dir / STATE_FILE
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return raw
        return {"corrupt": True}
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError):
        return {"corrupt": True}


def _write_state(auto_dir: Path, state: dict) -> None:
    auto_dir.mkdir(parents=True, exist_ok=True)
    tmp = auto_dir / (STATE_FILE + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, auto_dir / STATE_FILE)


def kit_status(auto_dir: Path, *, now: datetime | None = None,
               enabled: bool | None = None) -> dict:
    """Агрегированный статус автоматического kit (для /health, §5.3).

    Различает: KIT_OK (свежий), KIT_STALE (старше KIT_STALE_AFTER_HOURS),
    KIT_FAILED (последняя попытка провалилась), KIT_DISABLED,
    DURABLE_OFFSITE_UNAVAILABLE. НИКОГДА не подменяет kit-статус общим BACKUP_OK.
    enabled=False → KIT_DISABLED (механизм выключен — не деградация).
    """
    now = now or _utcnow()
    if enabled is False:
        return {
            "status": STATUS_KIT_DISABLED,
            "reason": "автоматический kit выключен (MC_KIT_AUTO_ENABLED/settings)",
            "auto_dir": str(auto_dir),
        }
    auto_dir = Path(auto_dir)
    state = load_state(auto_dir)
    last_success = _parse_iso(state.get("last_success_utc"))
    last_attempt = _parse_iso(state.get("last_attempt_utc"))
    if state.get("corrupt"):
        status, reason = STATUS_KIT_FAILED, "state-файл повреждён"
    elif not last_success and not last_attempt:
        status, reason = STATUS_KIT_STALE, "автоматический kit ещё не создавался"
    elif last_success is None:
        status, reason = STATUS_KIT_FAILED, str(state.get("last_reason") or "нет успешного kit")
    else:
        age_h = (now - last_success).total_seconds() / 3600.0
        if age_h > KIT_STALE_AFTER_HOURS:
            status = STATUS_KIT_STALE
            reason = f"последний успешный kit старше {KIT_STALE_AFTER_HOURS:.0f} ч ({age_h:.1f} ч)"
        elif last_attempt and last_attempt > last_success and state.get("last_status") != STATUS_KIT_OK:
            status = STATUS_KIT_FAILED
            reason = str(state.get("last_reason") or "последняя попытка провалилась")
        else:
            status, reason = STATUS_KIT_OK, "свежий автоматический kit"
    return {
        "status": status,
        "reason": reason,
        "auto_dir": str(auto_dir),
        "last_success_utc": state.get("last_success_utc"),
        "last_success_kit_dir": state.get("last_success_kit_dir"),
        "last_attempt_utc": state.get("last_attempt_utc"),
        "last_status": state.get("last_status"),
        "last_reason": state.get("last_reason"),
        "attempts_today": state.get("attempts_today", 0),
        "state_date": state.get("state_date"),
    }


def should_run_auto_kit(auto_dir: Path, *, now: datetime | None = None,
                        enabled: bool = True) -> tuple[bool, str]:
    """Решение о запуске (ТЗ §5.2): один успех в сутки UTC + ретрай-политика."""
    now = now or _utcnow()
    if not enabled:
        return False, "auto-kit выключен (MC_KIT_AUTO_ENABLED)"
    state = load_state(Path(auto_dir))
    today = now.strftime("%Y-%m-%d")
    state_date = state.get("state_date")
    # счётчики попыток — в рамках суток UTC
    attempts = state.get("attempts_today", 0) if state_date == today else 0
    last_success = _parse_iso(state.get("last_success_utc"))
    if KIT_MAX_ONE_SUCCESS_PER_UTC_DAY and last_success and \
            last_success.strftime("%Y-%m-%d") == today:
        return False, f"успешный kit за {today} уже создан (не более 1/сутки UTC)"
    if attempts >= KIT_MAX_ATTEMPTS_PER_DAY:
        return False, f"исчерпаны попытки за {today} ({attempts}/{KIT_MAX_ATTEMPTS_PER_DAY})"
    last_attempt = _parse_iso(state.get("last_attempt_utc"))
    if last_attempt and state.get("last_status") != STATUS_KIT_OK:
        # последняя попытка была провальной: ретрай только по cooldown
        since_min = (now - last_attempt).total_seconds() / 60.0
        if since_min < KIT_RETRY_COOLDOWN_MIN:
            return False, f"cooldown после провала ({since_min:.0f} < {KIT_RETRY_COOLDOWN_MIN} мин)"
    return True, "пора создавать автоматический kit"


def _load_kit_module():
    """Загрузка проверенного scripts/persistence/recovery_kit.py без пакета scripts.

    Каталог scripts/ не является python-пакетом (нет __init__.py), поэтому
    прямой `from scripts.persistence...` ненадёжен. Загружаем файл по пути
    (importlib), с кэшем на процесс. Модуль сам добавляет backend в sys.path
    и импортирует app.services.backup_verifier — внутри живого процесса это
    уже доступно."""
    global _kit_module_cache
    if _kit_module_cache is not None:
        return _kit_module_cache
    import importlib.util

    kit_path = Path(__file__).resolve().parents[2] / "scripts" / "persistence" / "recovery_kit.py"
    spec = importlib.util.spec_from_file_location("mc_recovery_kit", str(kit_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"recovery_kit.py не найден: {kit_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _kit_module_cache = mod
    return mod


_kit_module_cache = None


def run_auto_kit_once(*, db_path: str, storage_dir: str, repo_dir: str,
                      auto_dir: str | Path, offsite_durable_ok: bool,
                      enabled: bool = True, keep: int = 7,
                      min_free_bytes: int = 50 * 1024 * 1024,
                      min_db_size: int | None = None,
                      expected_release: str | None = None,
                      now: datetime | None = None) -> dict:
    """Одна контролируемая попытка автоматического kit (синхронная; тяжёлая сборка —
    в потоке вызывающего: asyncio.to_thread(run_auto_kit_once, ...)).

    expected_release: SHA подтверждённого release — согласованность live-кода
    проверяется против НЕГО (штатный деплой в дерево с другим HEAD — main —
    согласован, если продуктовые пути идентичны release). Если не задан —
    используется durable-состояние (state["expected_release_sha"]);
    после успешной сборки SHA запоминается в state (переживает рестарты).

    Возвращает {status, reason, kit_dir?, run_id}. Никогда не бросает исключений
    наружу (все провалы — в state + возвращаемый статус).
    """
    now = now or _utcnow()
    run_id = uuid.uuid4().hex[:12]
    auto_dir = Path(auto_dir)

    def result(status: str, reason: str, **extra) -> dict:
        return {"status": status, "reason": reason, "run_id": run_id,
                "utc": _iso(now), **extra}

    if not enabled:
        return result(STATUS_KIT_DISABLED, "auto-kit выключен (MC_KIT_AUTO_ENABLED)")

    # Durable-носитель обязателен (ТЗ Этапа 2: никакой «устойчивости» на ephemeral)
    if not offsite_durable_ok:
        return result(STATUS_DURABLE_UNAVAILABLE,
                      "durable-носитель недоступен — автоматический kit не строится")

    # Решение о запуске (быстрая проверка до блокировки)
    ok, why = should_run_auto_kit(auto_dir, now=now, enabled=enabled)
    if not ok:
        return result("SKIPPED", why)

    # Кросс-процессная блокировка + double-check state после захвата
    auto_dir.mkdir(parents=True, exist_ok=True)
    lock_path = auto_dir / LOCK_FILE
    with open(lock_path, "w") as lock_f:
        try:
            fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return result("SKIPPED", "другая автоматическая сборка уже выполняется (flock)")

        state = load_state(auto_dir)
        ok, why = should_run_auto_kit(auto_dir, now=now, enabled=enabled)
        if not ok:
            return result("SKIPPED", f"после захвата блокировки: {why}")

        # отметка попытки ДО сборки (переживает обрыв: попытка не теряется)
        today = now.strftime("%Y-%m-%d")
        prev_date = state.get("state_date")
        state["state_date"] = today
        state["attempts_today"] = (state.get("attempts_today", 0) + 1) if prev_date == today else 1
        state["last_attempt_utc"] = _iso(_utcnow())
        state["last_run_id"] = run_id
        state["last_status"] = "RUNNING"
        _write_state(auto_dir, state)

        # Сборка: проверенный Python API recovery-kit (без shell/зависимости от cwd)
        try:
            expected = expected_release or state.get("expected_release_sha") or None
            kit_res = _load_kit_module().build_kit(
                db=db_path, storage=storage_dir, repo=repo_dir,
                output=str(auto_dir), keep=keep,
                min_free_bytes=min_free_bytes,
                min_db_size=min_db_size,
                expected_release=expected)
        except Exception as exc:  # noqa: BLE001 — сборка не должна ронять воркер
            state = load_state(auto_dir)
            state["last_status"] = STATUS_KIT_FAILED
            state["last_reason"] = f"{type(exc).__name__}: {exc}"[:300]
            state["finished_utc"] = _iso(_utcnow())
            _write_state(auto_dir, state)
            return result(STATUS_KIT_FAILED, state["last_reason"])

        state = load_state(auto_dir)
        state["finished_utc"] = _iso(_utcnow())
        if kit_res.get("status") == "BACKUP_OK" and kit_res.get("exit_code") == 0:
            state["last_status"] = STATUS_KIT_OK
            state["last_success_utc"] = state["last_attempt_utc"]
            state["last_success_kit_dir"] = kit_res.get("kit_dir")
            state["last_reason"] = None
            state["attempts_today"] = 0  # успех сбрасывает счётчик попыток
            if expected_release:
                # запоминаем проверенный release — сборки после рестартов берут
                # его из durable-состояния (Этап 6)
                state["expected_release_sha"] = expected_release
            # PERSISTENCE R2 (Этап 4): ретенция ТОЛЬКО после публикации нового
            # комплекта; старые поколения не удаляются до его существования.
            try:
                ret = retention_auto_generations(auto_dir, keep=keep,
                                                 verified_kit_dir=kit_res.get("kit_dir"))
                state["last_retention"] = {"removed": ret.get("removed"),
                                           "kept_count": len(ret.get("kept", [])),
                                           "protected": ret.get("protected", [])[:5]}
            except Exception as exc:  # noqa: BLE001 — ретенция не валит успех kit
                state["last_retention"] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
            _write_state(auto_dir, state)
            return result(STATUS_KIT_OK, "полный recovery kit создан и самопроверен",
                          kit_dir=kit_res.get("kit_dir"),
                          retention=state.get("last_retention"))
        state["last_status"] = STATUS_KIT_FAILED
        state["last_reason"] = str(kit_res.get("reason") or kit_res.get("status") or "неизвестный отказ")[:300]
        _write_state(auto_dir, state)
        return result(STATUS_KIT_FAILED, state["last_reason"],
                      kit_output=kit_res.get("output_dir"))


def retention_auto_generations(auto_dir: str | Path, keep: int = 7,
                               *, verified_kit_dir: str | None = None,
                               min_keep_generations: int = 1) -> dict:
    """Ретенция АВТОМАТИЧЕСКИХ поколений (Этап 3/4; подробно — Этап 4).

    Удаляются ТОЛЬКО каталоги модульного шаблона modulcontrol-kit-<ts>[-N] внутри
    auto_dir (автоматические поколения), сверх последних keep, и только если
    (а) новый kit опубликован и проверен (verified_kit_dir), (б) остаётся минимум
    min_keep_generations поколений, (в) каталог не является единственным
    источником состояния (проверка по факту наличия других поколений).
    Ручные checkpoints/снапшоты/исходные архивы (вне auto_dir) НЕ трогаются.
    """
    auto_dir = Path(auto_dir)
    report: dict = {"removed": [], "kept": [], "protected": [],
                    "policy_keep": keep, "skipped_reason": None}
    if not auto_dir.exists():
        report["skipped_reason"] = "auto_dir отсутствует"
        return report
    gens = sorted([p for p in auto_dir.glob("modulcontrol-kit-*") if p.is_dir()],
                  key=lambda p: p.name, reverse=True)  # timestamp в имени — детерминированный порядок (новые первее)
    if not gens:
        report["skipped_reason"] = "нет автоматических поколений"
        return report
    if verified_kit_dir is None:
        # удаление разрешено только после публикации/проверки нового комплекта
        report["skipped_reason"] = "нет подтверждённого нового комплекта — ничего не удаляется"
        report["kept"] = [p.name for p in gens]
        return report
    # новый kit обязан существовать и быть среди поколений
    if not any(p.resolve() == Path(verified_kit_dir).resolve() for p in gens):
        report["skipped_reason"] = "verified_kit_dir не в auto_dir — ничего не удаляется"
        report["kept"] = [p.name for p in gens]
        return report
    deletable = [p for p in gens if p.resolve() != Path(verified_kit_dir).resolve()]
    # минимум поколений сохраняется всегда (защита единственного источника)
    if len(gens) - 1 < min_keep_generations:
        report["skipped_reason"] = f"осталось бы меньше {min_keep_generations} поколений"
        report["kept"] = [p.name for p in gens]
        return report
    keep_names = {p.name for p in gens[:keep]}
    surviving = len(gens)
    for p in sorted(deletable, key=lambda x: x.name):  # старые — первыми (timestamp в имени)
        if p.name in keep_names:
            report["protected"].append(p.name)
            continue
        if surviving - 1 < max(keep, min_keep_generations):
            report["protected"].append(p.name)
            continue
        try:
            import shutil

            shutil.rmtree(p, ignore_errors=False)
            report["removed"].append(p.name)
            surviving -= 1
        except OSError as e:
            report["protected"].append(f"{p.name} ({type(e).__name__})")
    report["kept"] = [p.name for p in gens if p.name not in report["removed"]]
    return report


def attach_auto_kit_to_maintenance(maintenance_result: dict) -> dict:
    """Точка подключения к ежедневному обслуживанию (§5.2): добавить auto-kit этап.

    Возвращает обновлённый результат run_daily_maintenance с ключом "auto_kit".
    Сбой этапа изолирован: не влияет на остальные шаги обслуживания.
    """
    from app.core.config import BASE_DIR, settings  # noqa: E402 — thread-safe
    from app.core.offsite import get_offsite_resolution  # noqa: E402

    env_flag = os.environ.get("MC_KIT_AUTO_ENABLED", "").strip()
    enabled = (env_flag == "1") if env_flag else bool(getattr(settings, "kit_auto_enabled", False))
    res = get_offsite_resolution(settings)
    auto_dir = default_auto_dir(res.durable_path if res.durable_available else res.path)
    outcome = run_auto_kit_once(
        db_path=str(Path(settings.database_url.replace("sqlite+aiosqlite:///", ""))),
        storage_dir=str(settings.storage_dir),
        repo_dir=str(BASE_DIR.parents[1]),  # корень Git-репозитория (my-project)
        auto_dir=auto_dir,
        offsite_durable_ok=res.durable_available and res.durable_status != STATUS_DURABLE_UNAVAILABLE,
        enabled=enabled,
        keep=int(getattr(settings, "kit_auto_keep", 7)),
        expected_release=(os.environ.get("MC_KIT_EXPECTED_RELEASE", "").strip() or None),
    )
    maintenance_result["auto_kit"] = outcome
    maintenance_result["auto_kit_status"] = kit_status(auto_dir)
    return maintenance_result
