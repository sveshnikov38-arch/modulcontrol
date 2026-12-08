"""Integration SDK (W14 Block E, ТЗ ч.12 §12.71-12.72, §12.52, §12.60-12.61, §12.70).

Внутренний SDK коннекторов: BaseConnector + ConnectorContract + RateLimiter +
sandbox-гард. Все коннекторы внешних систем строятся на этом базовом классе;
существующие провайдеры app/services/connectors.py остаются HTTP-адаптерами
(живые системы), SDK-коннекторы — контрактная надстройка и mock-провайдеры
для режима TEST (честно помечены mock=True).
"""
from app.integrations.sdk import (  # noqa: F401
    BaseConnector,
    ConnectorContract,
    ConnectorResult,
    RateLimitExceeded,
    RateLimiter,
    SandboxViolation,
    SyncStrategy,
    preferred_sync_strategy,
)

__all__ = [
    "BaseConnector",
    "ConnectorContract",
    "ConnectorResult",
    "RateLimitExceeded",
    "RateLimiter",
    "SandboxViolation",
    "SyncStrategy",
    "preferred_sync_strategy",
]
