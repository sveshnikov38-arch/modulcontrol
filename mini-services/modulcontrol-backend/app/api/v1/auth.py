"""Auth API: регистрация/вход/refresh/me, demo-вход, вход сотрудника (ТЗ 5.6, 8.54; запрос 12)."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.billing import TRIAL_DAYS, billing_summary
from app.core.config import settings
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import ok
from app.core.errors import ConflictError, Unauthorized, ValidationFailed
from app.core.security import (create_access_token, create_refresh_token, decode_token,
                               hash_password, verify_password)
from app.models.tenancy import Organization, OrganizationMember, Role, User, UserRole
from app.services import session_registry
from app.services.mfa import (consume_backup_code, create_mfa_token, decrypt_secret, encrypt_secret,
                              enroll_secret, generate_backup_codes, hash_backup_codes, verify_code,
                              verify_mfa_token)
from app.services.security_service import DEFAULT_SECURITY_SETTINGS, get_security_settings, \
    validate_password_policy

router = APIRouter()


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    first_name: str = ""
    last_name: str = ""
    organization_name: str = ""


class LoginIn(BaseModel):
    email: EmailStr
    password: str
    # Второй шаг MFA-логина (ТЗ 13.11): после ответа {mfa_required, mfa_token} клиент
    # повторяет запрос с mfa_token + кодом (TOTP или одноразовый backup-код).
    mfa_token: str | None = None
    code: str | None = None


class EmployeeLoginIn(BaseModel):
    """Вход сотрудника: ID компании + выданный логин + пароль (запрос 12.2)."""
    company_code: str = Field(min_length=4, max_length=32)
    login: str = Field(min_length=2, max_length=128)
    password: str = Field(min_length=1, max_length=128)


class RefreshIn(BaseModel):
    refresh_token: str


class MfaVerifyIn(BaseModel):
    """Подтверждение enroll / отключение MFA: TOTP-код или одноразовый backup-код."""
    code: str = Field(min_length=3, max_length=16)


MfaDisableIn = MfaVerifyIn


def refresh_token_jwt_jti(token: str) -> str:
    """jti из refresh-токена (для реестра сессий); token уже создан нами."""
    payload = decode_token(token)
    return str((payload or {}).get("jti") or "")


def _user_payload(user: User, organization: Organization, permissions: set[str], roles: list[str]) -> dict:
    return {
        "user": {"id": user.id, "email": user.email, "first_name": user.first_name,
                 "last_name": user.last_name, "full_name": f"{user.first_name} {user.last_name}".strip(),
                 "mfa_enabled": bool(user.mfa_enabled)},
        "organization": {"id": organization.id, "name": organization.name, "plan": organization.plan,
                         "is_demo": organization.is_demo, "currency": organization.currency,
                         "org_code": organization.org_code, "billing": billing_summary(organization)},
        "permissions": sorted(permissions),
        "roles": roles,
    }


async def _new_org_code(session: AsyncSession) -> str:
    """Публичный ID компании вида MC-XXXXXX (сотрудник вводит его при входе)."""
    import secrets
    import string

    alphabet = string.ascii_uppercase + string.digits
    for _ in range(20):
        code = "MC-" + "".join(secrets.choice(alphabet) for _ in range(6))
        exists = (await session.execute(
            select(Organization.id).where(Organization.org_code == code))).scalars().first()
        if not exists:
            return code
    return "MC-" + secrets.token_hex(4).upper()


async def _load_permissions(session: AsyncSession, user_id: str, org_id: str) -> tuple[set[str], list[str]]:
    from app.core.context import _load_permissions as load

    return await load(session, user_id, org_id)


@router.post("/auth/register")
async def register(body: RegisterIn, session: AsyncSession = Depends(get_session)):
    """Регистрация: создаёт организацию + пользователя OWNER (лендинг → ЛК)."""
    existing = (await session.execute(select(User).where(User.email == body.email))).scalars().first()
    if existing:
        raise ConflictError("Пользователь с таким email уже существует", code="USER_EXISTS")
    # W14 Block G (R-13-061): политика паролей применяется и на регистрации
    # (для новой организации — дефолтная политика; сложность включается админом org).
    validate_password_policy(body.password, DEFAULT_SECURITY_SETTINGS["password_policy"])
    user = User(email=body.email, password_hash=hash_password(body.password),
                first_name=body.first_name, last_name=body.last_name)
    session.add(user)
    # Регистрация запускает пробный период 5 дней с полным функционалом (запрос 12.1)
    org = Organization(name=body.organization_name or f"Организация {body.email.split('@')[0]}",
                       plan="TRIAL", subscription_status="TRIAL",
                       trial_ends_at=utcnow() + dt.timedelta(days=TRIAL_DAYS),
                       org_code=await _new_org_code(session))
    session.add(org)
    await session.flush()
    session.add(OrganizationMember(organization_id=org.id, user_id=user.id))
    owner_role = (await session.execute(
        select(Role).where(Role.organization_id.is_(None), Role.name == "OWNER"))).scalars().first()
    if owner_role:
        session.add(UserRole(user_id=user.id, role_id=owner_role.id, organization_id=org.id))
    await audit_service.audit(session, entity_type="user", entity_id=user.id, action="REGISTER",
                              organization_id=org.id, source="WEB_UI")
    await session.commit()
    permissions, roles = await _load_permissions(session, user.id, org.id)
    return ok({
        "access_token": create_access_token(user.id, org.id),
        "refresh_token": create_refresh_token(user.id, org.id),
        **_user_payload(user, org, permissions, roles),
    })


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, session: AsyncSession = Depends(get_session)):
    user = (await session.execute(select(User).where(User.email == body.email))).scalars().first()
    if not user or not verify_password(body.password, user.password_hash):
        await audit_service.security_event(session, event_type="LOGIN_FAILED",
                                           details={"email": body.email},
                                           ip_address=request.client.host if request.client else None)
        await session.commit()
        raise Unauthorized("Неверный email или пароль")
    if user.status != "ACTIVE":
        raise Unauthorized("Учётная запись деактивирована")
    member = (await session.execute(select(OrganizationMember).where(OrganizationMember.user_id == user.id))).scalars().first()
    if not member:
        raise Unauthorized("Пользователь не привязан к организации")
    org = (await session.execute(select(Organization).where(Organization.id == member.organization_id))).scalar_one()
    # MFA (ТЗ 13.11): если включена — токены не выдаём, второй шаг через mfa_token (5 мин).
    if user.mfa_enabled:
        if not body.mfa_token:
            return ok({"mfa_required": True, "mfa_token": create_mfa_token(user.id, org.id)})
        mfa_payload = verify_mfa_token(body.mfa_token)
        if not mfa_payload or mfa_payload.get("sub") != user.id or mfa_payload.get("org") != org.id:
            raise Unauthorized("mfa_token недействителен или истёк")
        consumed = None
        secret = decrypt_secret(user.mfa_secret)
        if verify_code(secret, body.code):
            pass  # TOTP-код верен
        else:
            consumed = consume_backup_code(body.code, user.mfa_backup_codes)
            if not consumed:
                raise Unauthorized("Неверный код двухфакторной аутентификации")
        if consumed is not None:
            user.mfa_backup_codes = consumed  # одноразовый backup-код удалён из списка
    # W14 Block G (R-13-061): требование MFA для всех пользователей организации —
    # вход без включённой MFA отклоняется (403 MFA_REQUIRED), даже без TOTP.
    org_security = get_security_settings(org)
    if org_security.get("mfa_required") and not user.mfa_enabled:
        await audit_service.security_event(
            session, event_type="MFA_REQUIRED_LOGIN_DENIED", user_id=user.id,
            organization_id=org.id,
            ip_address=request.client.host if request.client else None)
        await session.commit()
        from app.core.errors import Forbidden

        raise Forbidden("Организация требует двухфакторную аутентификацию — включите MFA",
                        code="MFA_REQUIRED")
    user.last_login_at = utcnow()
    await audit_service.security_event(session, event_type="LOGIN", user_id=user.id,
                                       organization_id=org.id,
                                       ip_address=request.client.host if request.client else None)
    access_token = create_access_token(user.id, org.id)
    refresh_token = create_refresh_token(user.id, org.id)
    await session.commit()
    permissions, roles = await _load_permissions(session, user.id, org.id)
    # W14 Block G (R-13-008): device tracking — сессия регистрируется в реестре
    # (процесс-локальный, честный статус см. session_registry)
    session_registry.register(refresh_token_jwt_jti(refresh_token), user_id=user.id,
                              organization_id=org.id,
                              user_agent=request.headers.get("user-agent"),
                              ip_address=request.client.host if request.client else None,
                              created_at=utcnow())
    return ok({
        "access_token": access_token,
        "refresh_token": refresh_token,
        **_user_payload(user, org, permissions, roles),
    })


@router.post("/auth/mfa/enroll")
async def mfa_enroll(auth: AuthContext = Depends(get_auth), session: AsyncSession = Depends(get_session)):
    """Начать привязку MFA: генерирует и сохраняет (зашифрованным) новый TOTP-секрет.

    mfa_enabled не включает — до /auth/mfa/verify. Повторный enroll перегенерирует секрет
    (старый становится недействительным). Ответ содержит secret ровно один раз (ТЗ 13.39).
    """
    user = (await session.execute(select(User).where(User.id == auth.user_id))).scalars().first()
    if not user:
        raise Unauthorized()
    secret, otpauth_url = enroll_secret(user.email)
    user.mfa_secret = encrypt_secret(secret)
    user.mfa_backup_codes = None
    await audit_service.security_event(session, event_type="MFA_ENROLL", user_id=user.id,
                                       organization_id=auth.organization_id,
                                       ip_address=None)
    await session.commit()
    return ok({"secret": secret, "otpauth_url": otpauth_url})


@router.post("/auth/mfa/verify")
async def mfa_verify(body: MfaVerifyIn, auth: AuthContext = Depends(get_auth),
                     session: AsyncSession = Depends(get_session)):
    """Подтвердить привязку: проверка TOTP-кода → mfa_enabled=True + одноразовые backup-коды."""
    user = (await session.execute(select(User).where(User.id == auth.user_id))).scalars().first()
    if not user:
        raise Unauthorized()
    secret = decrypt_secret(user.mfa_secret)
    if not secret:
        raise ValidationFailed("MFA не инициализирована — сначала POST /auth/mfa/enroll")
    if not verify_code(secret, body.code):
        raise Unauthorized("Неверный код подтверждения")
    user.mfa_enabled = True
    user.mfa_enrolled_at = utcnow()
    backup_codes = generate_backup_codes()
    user.mfa_backup_codes = hash_backup_codes(backup_codes)
    await audit_service.security_event(session, event_type="MFA_ENABLED", user_id=user.id,
                                       organization_id=auth.organization_id)
    await session.commit()
    # plaintext-коды показываются один раз (ТЗ 13.36); в БД — только sha256-хеши
    return ok({"enabled": True, "backup_codes": backup_codes})


@router.post("/auth/mfa/disable")
async def mfa_disable(body: MfaDisableIn, auth: AuthContext = Depends(get_auth),
                      session: AsyncSession = Depends(get_session)):
    """Отключить MFA: нужен текущий TOTP-код или неиспользованный backup-код."""
    user = (await session.execute(select(User).where(User.id == auth.user_id))).scalars().first()
    if not user:
        raise Unauthorized()
    if not user.mfa_enabled and not user.mfa_secret:
        raise ValidationFailed("MFA не включена")
    if not verify_code(decrypt_secret(user.mfa_secret), body.code) and \
            not consume_backup_code(body.code, user.mfa_backup_codes):
        raise Unauthorized("Неверный код подтверждения")
    user.mfa_enabled = False
    user.mfa_secret = None  # секрет затираем (ТЗ 26-d)
    user.mfa_backup_codes = None
    user.mfa_enrolled_at = None
    await audit_service.security_event(session, event_type="MFA_DISABLED", user_id=user.id,
                                       organization_id=auth.organization_id)
    await session.commit()
    return ok({"enabled": False})


@router.post("/auth/employee-login")
async def employee_login(body: EmployeeLoginIn, request: Request,
                         session: AsyncSession = Depends(get_session)):
    """Вход сотрудника по ID компании (MC-XXXXXX), выданному логину и паролю (запрос 12.2).

    Доступ отзывается удалением сотрудника из организации (DELETE /users/{id}) —
    после этого логин/пароль больше не работают.
    """
    code = body.company_code.strip().upper()
    org = (await session.execute(select(Organization).where(
        func.upper(Organization.org_code) == code))).scalars().first()
    if not org:
        raise Unauthorized("Организация с таким ID компании не найдена")
    login = body.login.strip().lower()
    user = (await session.execute(
        select(User)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(OrganizationMember.organization_id == org.id,
               or_(func.lower(User.username) == login, func.lower(User.email) == login))
    )).scalars().first()
    if not user or not verify_password(body.password, user.password_hash):
        await audit_service.security_event(session, event_type="LOGIN_FAILED",
                                           details={"company_code": code, "login": login},
                                           ip_address=request.client.host if request.client else None)
        await session.commit()
        raise Unauthorized("Неверный логин или пароль")
    if user.status != "ACTIVE":
        raise Unauthorized("Доступ отключён администратором организации")
    # W14 Block G (R-13-061): mfa_required действует и на входе сотрудника
    org_security = get_security_settings(org)
    if org_security.get("mfa_required") and not user.mfa_enabled:
        await audit_service.security_event(
            session, event_type="MFA_REQUIRED_LOGIN_DENIED", user_id=user.id,
            organization_id=org.id,
            ip_address=request.client.host if request.client else None)
        await session.commit()
        from app.core.errors import Forbidden

        raise Forbidden("Организация требует двухфакторную аутентификацию — включите MFA",
                        code="MFA_REQUIRED")
    user.last_login_at = utcnow()
    await audit_service.security_event(session, event_type="LOGIN", user_id=user.id,
                                       organization_id=org.id, details={"mode": "EMPLOYEE"},
                                       ip_address=request.client.host if request.client else None)
    await session.commit()
    permissions, roles = await _load_permissions(session, user.id, org.id)
    access_token = create_access_token(user.id, org.id)
    refresh_token = create_refresh_token(user.id, org.id)
    session_registry.register(refresh_token_jwt_jti(refresh_token), user_id=user.id,
                              organization_id=org.id,
                              user_agent=request.headers.get("user-agent"),
                              ip_address=request.client.host if request.client else None,
                              created_at=utcnow())
    return ok({
        "access_token": access_token,
        "refresh_token": refresh_token,
        **_user_payload(user, org, permissions, roles),
    })


@router.post("/auth/demo")
async def demo_login(session: AsyncSession = Depends(get_session)):
    """Демо-вход с лендинга: read-only аккаунт с демо-данными (ТЗ: демо прямо на сайте)."""
    from app.models.tenancy import OrganizationMember as OM

    org = (await session.execute(select(Organization).where(Organization.is_demo.is_(True)))).scalars().first()
    if not org:
        raise Unauthorized("Демо-режим недоступен")
    demo_user = (await session.execute(
        select(User).join(OM, OM.user_id == User.id).where(OM.organization_id == org.id, User.email.like("demo@%"))
    )).scalars().first()
    if not demo_user:
        raise Unauthorized("Демо-пользователь не найден")
    permissions, roles = await _load_permissions(session, demo_user.id, org.id)
    # Демо: роль VIEWER — read-only права на все контуры (безопасно: изменения требуют write-прав).
    # ВАЖНО: возвращаем РЕАЛЬНЫЕ права токена, чтобы UI-гейтинг совпадал с ответами API.
    return ok({
        "access_token": create_access_token(demo_user.id, org.id),
        "refresh_token": create_refresh_token(demo_user.id, org.id),
        **_user_payload(demo_user, org, permissions, roles),
    })


@router.post("/auth/refresh")
async def refresh(body: RefreshIn, request: Request,
                  session: AsyncSession = Depends(get_session)):
    payload = decode_token(body.refresh_token)
    if not payload or payload.get("typ") != "refresh":
        raise Unauthorized("Refresh token недействителен")
    # P1-7: отозванный refresh (logout/ротация) не проходит
    jti = payload.get("jti")
    if jti:
        from app.models.system import RevokedToken

        revoked = (await session.execute(select(RevokedToken).where(
            RevokedToken.jti == jti))).scalars().first()
        if revoked:
            await audit_service.security_event(
                session, event_type="TOKEN_REVOKED",
                details={"reason": "refresh_attempt_with_revoked_token", "jti": jti[:16]})
            await session.commit()
            session_registry.revoke(jti)  # реестр сессий синхронно чистит запись
            raise Unauthorized("Сессия отозвана: обновление невозможно")
    user = (await session.execute(select(User).where(User.id == payload["sub"]))).scalars().first()
    org = (await session.execute(select(Organization).where(Organization.id == payload["org"]))).scalar_one_or_none()
    if not user or not org:
        raise Unauthorized("Пользователь или организация не найдены")
    # W14 Block G (R-13-008): РЕАЛЬНАЯ ротация refresh-токена — использованный jti
    # отзывается (revoked_tokens), повторное использование старого refresh → 401.
    # Окно использования старого токена сокращено с 30 дней до одного обмена.
    if jti:
        from app.models.system import RevokedToken

        expires_at = payload.get("exp")
        import datetime as _dt

        exp_dt = (_dt.datetime.fromtimestamp(expires_at, tz=_dt.timezone.utc).replace(tzinfo=None)
                  if expires_at else utcnow())
        session.add(RevokedToken(jti=jti, expires_at=exp_dt))
    await audit_service.security_event(
        session, event_type="REFRESH_ROTATED", user_id=user.id, organization_id=org.id,
        details={"jti": str(jti)[:16]})
    await session.commit()
    session_registry.revoke(jti)
    permissions, roles = await _load_permissions(session, user.id, org.id)
    new_access = create_access_token(user.id, org.id)
    new_refresh = create_refresh_token(user.id, org.id)
    session_registry.register(refresh_token_jwt_jti(new_refresh), user_id=user.id,
                              organization_id=org.id,
                              user_agent=request.headers.get("user-agent"),
                              ip_address=request.client.host if request.client else None,
                              created_at=utcnow())
    return ok({
        "access_token": new_access,
        "refresh_token": new_refresh,
        **_user_payload(user, org, permissions, roles),
    })


class LogoutIn(BaseModel):
    refresh_token: str | None = None


@router.post("/auth/logout")
async def logout(body: LogoutIn | None = None,
                 session: AsyncSession = Depends(get_session),
                 auth: AuthContext = Depends(get_auth)):
    """P1-7: logout отзывает refresh-токен (jti → revocation list) — сессия реально
    разрывается; access-токен остаётся валиден до истечения (stateless, ≤12 ч,
    минимум привилегий документирован). Попытка refresh отозванным jti → 401.

    W14 Block G: идемпотентен (повторный logout того же jti — не 500) и чистит
    запись в реестре сессий (R-13-008).
    """
    from app.core.security import decode_token as _decode

    if body and body.refresh_token:
        payload = _decode(body.refresh_token)
        if payload and payload.get("typ") == "refresh" and payload.get("jti"):
            from datetime import datetime as _dt, timezone as _tz

            exp = payload.get("exp")
            expires_at = _dt.fromtimestamp(exp, tz=_tz.utc).replace(tzinfo=None) if exp else utcnow()
            from app.models.system import RevokedToken

            existing = (await session.execute(select(RevokedToken).where(
                RevokedToken.jti == payload["jti"]))).scalars().first()
            if not existing:  # идемпотентность: jti уже отозван (напр. ротацией) — не дублируем
                session.add(RevokedToken(jti=payload["jti"], expires_at=expires_at))
                await audit_service.security_event(
                    session, event_type="TOKEN_REVOKED",
                    user_id=auth.user_id, organization_id=auth.organization_id,
                    details={"jti": payload["jti"][:16], "source": "logout"})
            session_registry.revoke(payload["jti"])
            await session.commit()
    return ok({"status": "OK"})


class ReauthIn(BaseModel):
    """R-13-010: повторная аутентификация для критических операций."""
    password: str


@router.post("/auth/reauth")
async def reauth(body: ReauthIn, auth: AuthContext = Depends(get_auth),
                 session: AsyncSession = Depends(get_session)):
    """Повторная аутентификация (R-13-010): проверка пароля текущего пользователя

    → свежая пара токенов (iat = сейчас). Критические операции (PATCH
    /admin/security/settings, ротация API-ключей) требуют recent_auth: старый
    токен получает 403 REAUTH_REQUIRED → клиент вызывает этот эндпоинт.
    API-ключам недоступен (требуется пользовательская сессия).
    """
    if auth.actor_type != "USER":
        raise Unauthorized("Re-auth выполняется пользовательской сессией")
    user = (await session.execute(select(User).where(User.id == auth.user_id))).scalars().first()
    if not user or not verify_password(body.password, user.password_hash):
        await audit_service.security_event(session, event_type="REAUTH_FAILED",
                                           user_id=auth.user_id,
                                           organization_id=auth.organization_id)
        await session.commit()
        raise Unauthorized("Неверный пароль")
    await audit_service.security_event(session, event_type="REAUTH", user_id=user.id,
                                       organization_id=auth.organization_id)
    await session.commit()
    return ok({"access_token": create_access_token(user.id, auth.organization_id),
               "refresh_token": create_refresh_token(user.id, auth.organization_id)})


@router.get("/auth/sessions")
async def sessions(auth: AuthContext = Depends(get_auth)):
    """Активные сессии пользователя (R-13-008 device tracking).

    ЧЕСТНЫЙ СТАТУС: реестр процесс-локальный (без миграций); revocation —
    персистентный (revoked_tokens). Перезапуск бэкенда сбрасывает реестр.
    """
    return ok(session_registry.list_for_user(auth.user_id))


@router.get("/auth/me")
async def me(auth: AuthContext = Depends(get_auth), session: AsyncSession = Depends(get_session)):
    user = (await session.execute(select(User).where(User.id == auth.user_id))).scalars().first()
    org = (await session.execute(select(Organization).where(Organization.id == auth.organization_id))).scalar_one_or_none()
    if not user or not org:
        raise Unauthorized()
    return ok(_user_payload(user, org, auth.permissions, auth.roles))
