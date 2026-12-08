"""Block G (R-13-008): device/session tracking реестр сессий.

ЧЕСТНЫЙ СТАТУС (без миграций): реестр ПРОЦЕСС-ЛОКАЛЬНЫЙ (in-memory). Перезапуск
бэкенда сбрасывает его — в отличие от revocation (revoked_tokens в БД, персистентен).
Долгоживущий device-tracking требует отдельной таблицы (следующая миграция) —
см. docs/dev/SECURITY_POSTURE.md §Sessions. Реестр даёт: список активных
сессий пользователя (GET /auth/sessions), device (User-Agent), IP, время.
"""
from __future__ import annotations

import hashlib
import threading
from typing import Any

_LOCK = threading.Lock()
_SESSIONS: dict[str, dict[str, Any]] = {}  # jti → {user_id, organization_id, device, ip, created_at}


def _device_label(user_agent: str | None) -> str:
    """Негощящий ярлык устройства: тип клиента + короткий хеш UA (без утечки строк UA в API)."""
    ua = (user_agent or "unknown").strip()
    kind = "browser"
    low = ua.lower()
    if "python" in low or "httpx" in low or "curl" in low:
        kind = "api-client"
    elif "mobile" in low:
        kind = "mobile-browser"
    digest = hashlib.sha256(ua.encode()).hexdigest()[:8]
    return f"{kind}:{digest}"


def register(jti: str, *, user_id: str, organization_id: str,
             user_agent: str | None = None, ip_address: str | None = None,
             created_at: Any = None) -> dict[str, Any]:
    entry = {
        "jti": jti[:16],  # никогда полный jti наружу
        "user_id": user_id,
        "organization_id": organization_id,
        "device": _device_label(user_agent),
        "ip": ip_address,
        "created_at": created_at,
    }
    with _LOCK:
        _SESSIONS[jti] = entry
    return dict(entry)


def revoke(jti: str | None) -> bool:
    if not jti:
        return False
    with _LOCK:
        return _SESSIONS.pop(jti, None) is not None


def list_for_user(user_id: str) -> list[dict[str, Any]]:
    with _LOCK:
        rows = [dict(v) for v in _SESSIONS.values() if v.get("user_id") == user_id]
    rows.sort(key=lambda e: str(e.get("created_at") or ""), reverse=True)
    return rows


def active_count() -> int:
    with _LOCK:
        return len(_SESSIONS)
