"""Block G (R-13-006): адаптерная заготовка OAuth/OIDC/SSO.

ЧЕСТНЫЙ СТАТУС: adapter-no-creds. Механизм авторизационного кода описан и
зарезервирован (settings org: security.sso = {provider, issuer, client_id,
enabled}), внешние провайдеры в контуре отсутствуют — ТЗ 13.8 прямо допускает
подключение провайдеров отдельно («конкретные провайдеры подключаются
отдельно»). Любой вызов обмена кода/идентификации падает
NotImplementedError("adapter-no-creds") — fail-closed, никакой имитации логина.

Email+Password, MFA TOTP, API Keys (интеграционные принципалы = Service
Accounts) — реализованы (auth.py, mfa.py, apikeys.py, context.py).
"""
from __future__ import annotations

from typing import Any


class SsoNotConfigured(RuntimeError):
    """SSO не настроен для организации (security.sso.enabled=False)."""


class OAuthOidcAdapter:
    """OAuth2/OIDC Authorization Code Flow — каркас с честным отсутствием провайдера."""

    def __init__(self, org_settings: dict[str, Any]):
        sso = (org_settings or {}).get("sso") or {}
        self.provider = str(sso.get("provider") or "")
        self.issuer = str(sso.get("issuer") or "")
        self.client_id = str(sso.get("client_id") or "")
        self.enabled = bool(sso.get("enabled"))

    def authorize_url(self, redirect_uri: str, state: str) -> str:
        """URL авторизации провайдера. До подключения провайдера — отказ."""
        if not (self.enabled and self.issuer and self.client_id):
            raise SsoNotConfigured("SSO не настроен (security.sso)")
        raise NotImplementedError(
            "adapter-no-creds: OAuth/OIDC-провайдер не подключён в контуре "
            "(client_secret/эндпоинты провайдера отсутствуют)")

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        """Обмен кода на id_token/access_token. Fail-closed: имитации нет."""
        if not (self.enabled and self.issuer and self.client_id):
            raise SsoNotConfigured("SSO не настроен (security.sso)")
        raise NotImplementedError(
            "adapter-no-creds: обмен кода требует реального провайдера "
            "(discovery, JWKS, client_secret) — вне контура Block G")

    def verify_id_token(self, id_token: str) -> dict[str, Any]:
        raise NotImplementedError(
            "adapter-no-creds: проверка id_token требует JWKS провайдера")
