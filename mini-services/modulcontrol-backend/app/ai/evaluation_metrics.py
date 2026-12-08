"""AI Evaluation Metrics — чистая метрика-логика W15 Block C (ТЗ 7.45, 11.47, 14.23, 14.79-14.81).

Без доступа к БД/HTTP: считается из результатов прогона (per_case) и человеко-читаемых
агрегатов. Используется app/api/v1/evaluation.py (run/gate/compare) и unit-тестами
verdict-логики (tests/w15_block_ai_eval.py).

Метрики (ТЗ 11.47):
    extraction accuracy, matching precision/recall, FPR/FNR,
    confidence calibration (биннинг), schema validity,
    human acceptance rate, task completion rate.

Семантика confusion честная и минимальная (как в W14):
    - положительная проверка (по умолчанию) не прошла → FN (эталон ожидается,
      система не подтвердила);
    - отрицательная проверка (kind='negative') не прошла → FP (система выдала
      то, чего быть не должно).

Regression Gate (ТЗ 11.49) и сравнение прогонов (ТЗ 7.45 run old → run new → compare;
14.79 деградация качества; 14.80 cost; 14.81 performance) — здесь же.
"""
from __future__ import annotations

# Биннинг калибровки (ТЗ 11.47): предсказанная уверенность → человеческое решение
CONFIDENCE_BINS: tuple[tuple[float, float, str], ...] = (
    (0.0, 0.5, "0-50"), (0.5, 0.7, "50-70"), (0.7, 0.9, "70-90"), (0.9, 1.01, "90-100"))

# Пороговые параметры Regression Gate (org.settings → одноимённые ключи;
# explicit gate в запросе переопределяет org-настройки)
GATE_SETTING_KEYS = {
    "min_score_percent": "ai_regression_gate_threshold_percent",
    "min_schema_validity_percent": "ai_regression_gate_schema_validity_percent",
    "max_critical_errors": "ai_regression_gate_max_critical_errors",
    "max_fp_rate": "ai_regression_gate_max_fp_rate",
    "min_accuracy": "ai_regression_gate_min_accuracy",
    "min_recall": "ai_regression_gate_min_recall",
    "blocking_policy": "ai_regression_gate_blocking_policy",
}
# Дефолты: гейт включён (критические ошибки блокируют), числовые пороги качества —
# выключены (0/1.0 = без ограничения), чтобы не ломать существующие прогоны W14.
GATE_DEFAULTS: dict = {
    "min_score_percent": 100.0, "min_schema_validity_percent": 100.0,
    "max_critical_errors": 0, "max_fp_rate": 1.0,
    "min_accuracy": 0.0, "min_recall": 0.0,
    "block_on_critical_errors": True, "blocking_policy": True,
}
# Пороги сравнения прогонов (ТЗ 7.45 compare; 14.79-14.81): деградация сверх
# допуска → regression-причина. Cost/latency — предупреждения, НЕ блокеры.
COMPARE_DEFAULTS: dict = {
    "accuracy_drop_tol": 0.05, "recall_drop_tol": 0.05, "precision_drop_tol": 0.05,
    "fp_rate_growth_tol": 0.05, "score_drop_tol_percent": 5.0,
    "cost_growth_tol_percent": 50.0, "latency_growth_tol_percent": 50.0,
}


# ---------------------------------------------------------------- confusion → rates

def confusion_counts(per_case: list[dict]) -> dict:
    """tp/fp/fn/tn из результатов проверок кейсов (kind='negative' — отрицательный эталон)."""
    tp = fp = fn = tn = 0
    for case in per_case or []:
        for chk in case.get("checks") or []:
            negative = isinstance(chk, dict) and chk.get("kind") == "negative"
            if chk.get("passed"):
                if negative:
                    tn += 1
                else:
                    tp += 1
            elif negative:
                fp += 1
            else:
                fn += 1
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn}


def rates_from_confusion(tp: int, fp: int, fn: int, tn: int) -> dict:
    """Точность/полнота/FPR/FNR из матрицы ошибок (None, если знаменатель 0)."""
    accuracy = (tp + tn) / (tp + tn + fp + fn) if (tp + tn + fp + fn) else None
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    f1 = (2 * precision * recall / (precision + recall)) \
        if precision is not None and recall is not None and (precision + recall) else None
    fpr = fp / (fp + tn) if (fp + tn) else None   # ложные срабатывания (ТЗ 11.47)
    fnr = fn / (fn + tp) if (fn + tp) else None   # пропущенные эталоны
    return {"accuracy": accuracy, "precision": precision, "recall": recall,
            "f1": f1, "fpr": fpr, "fnr": fnr}


def _r4(x: float | None) -> float | None:
    return round(x, 4) if x is not None else None


def compute_run_metrics(per_case: list[dict]) -> dict:
    """Полный набор метрик прогона (ТЗ 11.47, 14.23) из per_case прогона.

    Ключи W14 (accuracy/precision/recall/f1/checks/schema_validity_percent/…) сохранены —
    обратная совместимость golden→run→compare контракта.
    """
    per_case = per_case or []
    c = confusion_counts(per_case)
    rates = rates_from_confusion(c["tp"], c["fp"], c["fn"], c["tn"])
    schema_total = sum(1 for case in per_case if case.get("status") == "COMPLETED")
    schema_valid = sum(1 for case in per_case
                       if case.get("status") == "COMPLETED" and case.get("schema_valid"))
    completed = sum(1 for case in per_case if case.get("status") == "COMPLETED")
    durations = sorted(float(case["duration_ms"]) for case in per_case
                       if case.get("duration_ms") is not None)
    return {
        "checks": c,
        "accuracy": _r4(rates["accuracy"]),
        "precision": _r4(rates["precision"]),
        "recall": _r4(rates["recall"]),
        "f1": _r4(rates["f1"]),
        "fpr": _r4(rates["fpr"]),
        "fnr": _r4(rates["fnr"]),
        "schema_validity_percent": round(schema_valid / schema_total * 100, 2) if schema_total else None,
        "task_completion_rate": round(completed / len(per_case), 4) if per_case else None,
        "cases_total": len(per_case),
        "latency_ms": _latency_aggregate(durations),
    }


def _latency_aggregate(sorted_ms: list[float]) -> dict:
    if not sorted_ms:
        return {"avg": None, "p95": None, "max": None, "samples": 0}
    n = len(sorted_ms)
    p95 = sorted_ms[min(n - 1, max(0, int(n * 0.95) - 1))]
    return {"avg": round(sum(sorted_ms) / n, 1), "p95": round(p95, 1),
            "max": round(sorted_ms[-1], 1), "samples": n}


# ---------------------------------------------------------------- calibration + human

def calibration_from_confidence(samples: list[tuple[float, str]]) -> dict:
    """Confidence Calibration (ТЗ 11.47, 11.21): бакеты предсказанной уверенности ×
    человеческое решение (CONFIRMED=позитив, REJECTED=негатив; остальное вне калибровки).

    samples: [(confidence 0..1, feedback_type), …] из фактических записей ai_findings/ai_feedback.
    Нет пригодных образцов → insufficient=True, метрики не выдумываются.
    """
    usable = [(float(conf), ft) for conf, ft in (samples or [])
              if 0.0 <= float(conf) <= 1.0 and ft in ("CONFIRMED", "REJECTED")]
    bins_out = []
    brier_sum = brier_n = 0
    for lo, hi, label in CONFIDENCE_BINS:
        items = [(c, ft) for c, ft in usable if lo <= c < hi]
        confirmed = sum(1 for _, ft in items if ft == "CONFIRMED")
        acc = round(confirmed / len(items), 4) if items else None
        bins_out.append({
            "bucket": label, "samples": len(items), "confirmed": confirmed,
            "rejected": len(items) - confirmed,
            "human_acceptance_rate": acc,
            "avg_predicted_confidence": round(sum(c for c, _ in items) / len(items), 4) if items else None,
        })
        for c, ft in items:
            outcome = 1.0 if ft == "CONFIRMED" else 0.0
            brier_sum += (c - outcome) ** 2
            brier_n += 1
    return {
        "bins": bins_out,
        "brier_score": round(brier_sum / brier_n, 4) if brier_n else None,
        "calibrated_samples": brier_n,
        "insufficient": brier_n == 0,
    }


def human_feedback_metrics(feedback_rows: list[tuple[str, float | None]]) -> dict:
    """Human acceptance/correction/hallucination (ТЗ 14.23) из фактических записей.

    feedback_rows: [(feedback_type, finding_confidence|None), …].
    - acceptance_rate  = CONFIRMED / total;
    - correction_rate  = (CORRECTED + PARTIALLY_CORRECT) / total;
    - hallucination_flags — REJECTED/NOT_RELEVANT при confidence ≥ 0.6
      (AI был уверен, человек сказал «нет» — рабочее честное определение).
    Нет записей → 0-значения с insufficient=True (не выдумываем).
    """
    total = len(feedback_rows or [])
    if total == 0:
        return {"acceptance_rate": None, "correction_rate": None,
                "hallucination_flags": 0, "feedback_total": 0,
                "by_type": {}, "insufficient": True}
    confirmed = sum(1 for ft, _ in feedback_rows if ft == "CONFIRMED")
    corrected = sum(1 for ft, _ in feedback_rows if ft in ("CORRECTED", "PARTIALLY_CORRECT"))
    halluc = sum(1 for ft, conf in feedback_rows
                 if ft in ("REJECTED", "NOT_RELEVANT") and (conf is None or float(conf) >= 0.6))
    by_type: dict[str, int] = {}
    for ft, _ in feedback_rows:
        by_type[ft] = by_type.get(ft, 0) + 1
    return {"acceptance_rate": round(confirmed / total, 4),
            "correction_rate": round(corrected / total, 4),
            "hallucination_flags": halluc,
            "feedback_total": total, "by_type": by_type,
            "insufficient": False}


# ---------------------------------------------------------------- Regression Gate (11.49)

def resolve_thresholds(gate: dict | None, settings_map: dict | None) -> dict:
    """Явные пороги запроса → org-настройки → дефолты (в порядке приоритета)."""
    settings_map = dict(settings_map or {})
    gate = dict(gate or {})
    resolved = {}
    for key, setting in GATE_SETTING_KEYS.items():
        if gate.get(key) is not None:
            resolved[key] = gate[key]
        elif settings_map.get(setting) is not None:
            resolved[key] = settings_map[setting]
        else:
            resolved[key] = GATE_DEFAULTS[key]
    resolved["block_on_critical_errors"] = bool(
        gate.get("block_on_critical_errors", GATE_DEFAULTS["block_on_critical_errors"]))
    raw_policy = resolved.get("blocking_policy", GATE_DEFAULTS["blocking_policy"])
    if isinstance(raw_policy, str):
        raw_policy = raw_policy.strip().lower() not in ("false", "0", "no", "off", "warn")
    resolved["blocking_policy"] = bool(raw_policy)
    return resolved


def evaluate_gate(metrics: dict, score_percent: float, per_case: list[dict],
                  thresholds: dict) -> dict:
    """Regression Gate (ТЗ 11.49): качество ниже порога → FAIL.

    Проверки: score < min_score_percent; schema validity < порога; критические
    ошибки (FAILED-кейсы) при block_on_critical_errors; critical_errors >
    max_critical_errors; fpr > max_fp_rate; accuracy < min_accuracy;
    recall < min_recall. blocked = verdict FAIL **и** blocking_policy (ТЗ 11.49:
    политика блокировки — флаг конфигурации; false → рекомендательный режим).
    """
    thresholds = resolve_thresholds(thresholds, None)
    critical_errors = sum(1 for c in (per_case or []) if c.get("status") == "FAILED")
    reasons: list[str] = []
    if float(score_percent or 0) < float(thresholds["min_score_percent"]):
        reasons.append(f"score {score_percent}% < порога {thresholds['min_score_percent']}%")
    schema_pct = metrics.get("schema_validity_percent")
    if schema_pct is not None and schema_pct < float(thresholds["min_schema_validity_percent"]):
        reasons.append(f"schema validity {schema_pct}% < порога {thresholds['min_schema_validity_percent']}%")
    if thresholds["block_on_critical_errors"] and critical_errors:
        reasons.append(f"критические ошибки агента: {critical_errors} (FAILED-кейсы)")
    elif critical_errors > int(thresholds["max_critical_errors"]):
        reasons.append(f"critical_errors {critical_errors} > max_critical_errors {thresholds['max_critical_errors']}")
    fpr = metrics.get("fpr")
    if fpr is not None and fpr > float(thresholds["max_fp_rate"]):
        reasons.append(f"false positive rate {fpr} > max_fp_rate {thresholds['max_fp_rate']}")
    accuracy = metrics.get("accuracy")
    if accuracy is not None and accuracy < float(thresholds["min_accuracy"]):
        reasons.append(f"accuracy {accuracy} < min_accuracy {thresholds['min_accuracy']}")
    recall = metrics.get("recall")
    if recall is not None and recall < float(thresholds["min_recall"]):
        reasons.append(f"recall {recall} < min_recall {thresholds['min_recall']}")
    verdict = "FAIL" if reasons else "PASS"
    return {"verdict": verdict,
            "blocked": verdict == "FAIL" and thresholds["blocking_policy"],
            "blocking_policy": thresholds["blocking_policy"],
            "reasons": reasons,
            "thresholds": thresholds,
            "critical_errors": critical_errors}


# ---------------------------------------------------------------- Compare (7.45, 14.79-14.81)

def _delta(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return round(b - a, 4)


def _growth_percent(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    if float(a) <= 0:
        return None if float(b) <= 0 else 100.0
    return round((float(b) - float(a)) / float(a) * 100, 2)


def compare_runs(run_a: dict, run_b: dict, thresholds: dict | None = None) -> dict:
    """Сравнение двух прогонов golden dataset (ТЗ 7.45: Run old → Run new → Compare).

    Качество (accuracy/precision/recall/FPR/score/critical) сверх допуска →
    verdict FAIL с причинами — блокер выпуска (14.79). Cost (14.80) и latency
    (14.81) — ОТДЕЛЬНЫЙ компонент regressions: предупреждение, НЕ блокер
    (regressions.would_block всегда False — сигнал оптимизации, не gate).
    """
    tol = {**COMPARE_DEFAULTS, **(thresholds or {})}
    ma, mb = run_a.get("metrics") or {}, run_b.get("metrics") or {}
    ca, cb = ma.get("checks") or {}, mb.get("checks") or {}
    reasons: list[str] = []
    delta = {
        "accuracy": _delta(ma.get("accuracy"), mb.get("accuracy")),
        "precision": _delta(ma.get("precision"), mb.get("precision")),
        "recall": _delta(ma.get("recall"), mb.get("recall")),
        "fpr": _delta(ma.get("fpr"), mb.get("fpr")),
        "fnr": _delta(ma.get("fnr"), mb.get("fnr")),
        "score_percent": _delta(run_a.get("score_percent"), run_b.get("score_percent")),
    }
    if delta["accuracy"] is not None and delta["accuracy"] < -float(tol["accuracy_drop_tol"]):
        reasons.append(f"accuracy ↓ {ma.get('accuracy')} → {mb.get('accuracy')} "
                       f"(допуск {tol['accuracy_drop_tol']})")
    if delta["precision"] is not None and delta["precision"] < -float(tol["precision_drop_tol"]):
        reasons.append(f"precision ↓ {ma.get('precision')} → {mb.get('precision')}")
    if delta["recall"] is not None and delta["recall"] < -float(tol["recall_drop_tol"]):
        reasons.append(f"recall ↓ {ma.get('recall')} → {mb.get('recall')} "
                       f"(допуск {tol['recall_drop_tol']})")
    if delta["fpr"] is not None and delta["fpr"] > float(tol["fp_rate_growth_tol"]):
        reasons.append(f"false positive rate ↑ {ma.get('fpr')} → {mb.get('fpr')}")
    if delta["score_percent"] is not None and delta["score_percent"] < -float(tol["score_drop_tol_percent"]):
        reasons.append(f"score ↓ {run_a.get('score_percent')}% → {run_b.get('score_percent')}%")
    crit_a = int(run_a.get("critical_errors") or 0)
    crit_b = int(run_b.get("critical_errors") or 0)
    if crit_b > crit_a:
        reasons.append(f"критические ошибки ↑ {crit_a} → {crit_b}")

    # --- Cost / Performance regression (14.80-14.81): предупреждение, не блокер
    cost_a = (ma.get("cost") or {}).get("per_task")
    cost_b = (mb.get("cost") or {}).get("per_task")
    lat_a = (ma.get("latency_ms") or {}).get("avg")
    lat_b = (mb.get("latency_ms") or {}).get("avg")
    cost_growth = _growth_percent(cost_a, cost_b)
    lat_growth = _growth_percent(lat_a, lat_b)
    warnings: list[str] = []
    if cost_growth is not None and cost_growth > float(tol["cost_growth_tol_percent"]):
        warnings.append(f"cost_per_task ↑ {cost_a} → {cost_b} ({cost_growth}% > {tol['cost_growth_tol_percent']}%)")
    if lat_growth is not None and lat_growth > float(tol["latency_growth_tol_percent"]):
        warnings.append(f"latency_avg ↑ {lat_a}ms → {lat_b}ms ({lat_growth}% > {tol['latency_growth_tol_percent']}%)")
    regressions = {
        "cost_per_task": {"a": cost_a, "b": cost_b, "growth_percent": cost_growth,
                          "verdict": "REGRESSION" if (cost_growth is not None and cost_growth > float(tol["cost_growth_tol_percent"])) else "OK"},
        "latency_ms_avg": {"a": lat_a, "b": lat_b, "growth_percent": lat_growth,
                           "verdict": "REGRESSION" if (lat_growth is not None and lat_growth > float(tol["latency_growth_tol_percent"])) else "OK"},
        "warnings": warnings,
        "would_block": False,  # 14.80-14.81 — сигнал оптимизации; блокер — только качество
        "note": "Cost/latency regression — предупреждение (ТЗ 14.80-14.81); не входит в вердикт блокировки",
    }
    return {
        "agent_code": run_b.get("agent_code") or run_a.get("agent_code"),
        "run_a": {"id": run_a.get("id"), "score_percent": run_a.get("score_percent"),
                  "trigger": run_a.get("trigger"), "created_at": run_a.get("created_at"),
                  "binding": (run_a.get("details") or {}).get("binding")},
        "run_b": {"id": run_b.get("id"), "score_percent": run_b.get("score_percent"),
                  "trigger": run_b.get("trigger"), "created_at": run_b.get("created_at"),
                  "binding": (run_b.get("details") or {}).get("binding")},
        "metrics_a": {"accuracy": ma.get("accuracy"), "precision": ma.get("precision"),
                      "recall": ma.get("recall"), "fpr": ma.get("fpr"),
                      "checks": ca},
        "metrics_b": {"accuracy": mb.get("accuracy"), "precision": mb.get("precision"),
                      "recall": mb.get("recall"), "fpr": mb.get("fpr"),
                      "checks": cb},
        "delta": delta,
        "verdict": "FAIL" if reasons else "PASS",
        "reasons": reasons,
        "regressions": regressions,
        "would_block": bool(reasons),
        "thresholds": tol,
    }
