"""MODULCONTROL — конфигурация приложения (ТЗ Part 3 §config, Part 13)."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]  # backend/


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), env_file_encoding="utf-8", extra="ignore")

    app_name: str = "MODULCONTROL"
    app_version: str = "1.0.0"
    environment: str = "development"  # development | staging | production

    # --- Database (ТЗ Part 3 §8: PostgreSQL основная БД; локальная версия — SQLite) ---
    database_url: str = f"sqlite+aiosqlite:///{BASE_DIR / 'data' / 'modulcontrol.db'}"
    db_echo: bool = False
    # R-14-040 (ТЗ 14.48): safety statement limit для SQLite. Нативного
    # statement_timeout у SQLite нет — гард ставится через sqlite3 progress handler
    # (VM-шаги на один checkout соединения; см. app/core/db.install_statement_guard).
    # 0 = выключено. Щедрый дефолт: легитимные запросы не задевает, runaway — прерывает.
    sql_statement_steps_limit: int = 200_000_000

    # --- W17 infrastructure (R-04-063): Redis cache/queue adapter ---
    redis_url: str = ""  # пусто → in-memory fallback (SQLite demo/test контур)
    redis_max_connections: int = 10
    redis_retry_attempts: int = 3
    redis_retry_backoff_s: float = 0.2
    redis_breaker_threshold: int = 5
    redis_breaker_reset_s: float = 30.0

    # --- Security (ТЗ Part 3 §42, Part 13) ---
    jwt_secret: str = "change-me-in-production-modulcontrol"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60 * 12
    refresh_token_days: int = 30
    password_min_length: int = 8
    # P1-7: ОТДЕЛЬНЫЙ секрет шифрования секретов (Fernet, интеграции/webhook).
    # Пусто → совместимый derive от jwt_secret (старые шифро-блобы читаются);
    # в production обязателен собственный (validate_production_security).
    fernet_key: str = ""

    # --- Storage (ТЗ Part 3 §12: Object Storage; локально — файловая система) ---
    storage_backend: str = "local"  # local | s3 | webdav | sharepoint | gdrive | onedrive
    # W16-B (R-12-035): конфиг удалённых storage-адаптеров (JSON): {"base_url","username",
    # "password","tenant_id","client_id","client_secret","refresh_token","drive_id","site","path"}
    storage_remote_config: str = ""
    storage_dir: str = str(BASE_DIR / "data" / "storage")
    s3_endpoint_url: str = ""
    s3_bucket: str = "modulcontrol"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    signed_url_ttl_seconds: int = 600  # ТЗ 8.47: 5–15 минут
    # W1-2/DEF-015 (GAP-043): ОТДЕЛЬНЫЙ ключ подписи файловых ссылок — домен
    # файловых ссылок криптографически отделён от JWT-сессий (ротация ссылочного
    # ключа не инвалидирует сессии и наоборот). Пусто → детерминированный derive
    # от jwt_secret (HMAC, домен-разделитель) — обратная совместимость для
    # локальной сборки; production обязан задавать собственный
    # MODULCONTROL_DOCUMENT_LINK_SECRET.
    document_link_secret: str = ""

    # --- AI (ТЗ Part 3 §19-22, Part 7) ---
    ai_provider: str = "mock"  # mock | openai | gemini | openai-compatible
    # W14 Block D (R-11-025): каскад Model Fallback — основной провайдер →
    # резервные (через запятую, в порядке приоритета) → mock (детерминированный).
    ai_fallback_providers: str = ""
    ai_api_key: str = ""
    ai_base_url: str = ""  # для openai-compatible (LM Studio/vLLM и т.п.)
    ai_model_fast: str = "mock-fast"
    # MASTER SPEC W5 (H-документы): OCR-провайдер пайплайна документов
    # (ТЗ 15 ч.2, 21 ч.2, 3.82 ч.1): auto | tesseract | vision_llm | disabled.
    # auto = tesseract при доступном бинарнике, иначе OCR недоступен (документы-
    # сканы честно уходят в REVIEW_REQUIRED, а не в READY).
    ocr_provider: str = "auto"
    # MASTER SPEC W8 (безопасность, ТЗ 12.43): серверный секрет входящих
    # inbox-вебхуков. Задан → подпись X-Signature = HMAC(секрет, body)
    # ОБЯЗАТЕЛЬНА (секрет не принимается из запроса — иначе подпись бессмысленна).
    # Пусто → проверка подписи не выполняется (доступ всё равно требует auth).
    inbox_webhook_secret: str = ""
    # W14 Block E (ТЗ 12.43, R-08-033/R-12-040): усиление входящих вебхуков.
    # timestamp- freshness: True → заголовок X-Timestamp ОБЯЗАТЕЛЕН и должен быть
    # в пределах ±inbox_webhook_timestamp_tolerance_seconds; False (compat) —
    # проверяется только если заголовок передан.
    inbox_webhook_require_timestamp: bool = False
    inbox_webhook_timestamp_tolerance_seconds: int = 300
    # IP restrictions (ТЗ 12.43): comma-separated CIDR-список разрешённых
    # источников; пусто = ограничения выключены.
    inbox_webhook_ip_allowlist: str = ""
    # Rate limit входящих вебхуков на provider (запросов/минуту, ТЗ 12.43).
    inbox_webhook_rate_limit_per_minute: int = 120
    # MASTER SPEC W9 (безопасность, ТЗ 42 ч.2): доверие к proxy-заголовкам.
    # 0 (по умолчанию) = X-Forwarded-For ИГНОРИРУЕТСЯ (client IP из сокета) —
    # подмена заголовка не обходит rate limit и не портит журналы.
    # N>0 = за N доверенными прокси берётся N-й справа адрес (канонический
    # алгоритм rightmost-untrusted); включать только при реальном прокси.
    trusted_proxy_hops: int = 0
    ai_model_reasoning: str = "mock-reasoning"
    ai_embedding_model: str = "mock-embedding"
    ai_monthly_budget_limit: float = 0  # 0 = без лимита (ТЗ 11.43)

    # W17 Block B (R-07-083): реальный провайдер ZAI (GLM) через локальный
    # Node-шлюз mini-services/zai-llm-gateway (OpenAI-совместимый
    # POST /v1/chat/completions на :3016; SDK-ключи читает сам шлюз из
    # /etc/.z-ai-config — backend ключей не знает). Ключ шлюза опционален:
    # MC_AI_ZAI_API_KEY уходит как Bearer, пусто → заголовок не отправляется.
    ai_zai_base_url: str = "http://127.0.0.1:3016/v1"
    ai_zai_model: str = "glm-4.6"
    ai_zai_api_key: str = ""  # НЕ логируется, не попадает в ответы API
    # Устойчивость вызова: таймауты connect/read; retries с экспоненциальным
    # backoff+jitter (не более ai_max_retries попыток); circuit breaker
    # (ai_breaker_threshold подряд неудач → OPEN на ai_breaker_open_seconds,
    # затем HALF-OPEN пробная попытка); rate limit accounting (окно 60s).
    ai_timeout_connect_s: float = 5.0
    ai_timeout_read_s: float = 120.0
    ai_max_retries: int = 3
    ai_breaker_threshold: int = 3
    ai_breaker_open_seconds: float = 30.0
    ai_rate_limit_per_minute: int = 60  # 0 = учёт выключен (только наблюдаемость)

    # --- Rate limiting (ТЗ 13.58) ---
    rate_limit_login_per_minute: int = 10
    rate_limit_api_per_minute: int = 600

    # --- Upload limits (ТЗ 13.27) ---
    upload_max_bytes: int = 100 * 1024 * 1024
    upload_allowed_extensions: str = ".pdf,.docx,.xlsx,.xls,.csv,.txt,.png,.jpg,.jpeg,.eml,.zip,.json,.xml"

    # --- W17 Block E (R-03-043): антивирусный конвейер загрузок (file security) ---
    # Policy gate: конвейер ВЫКЛЮЧЕН по умолчанию (антивирус_enabled=False →
    # scan_and_gate — no-op passthrough, существующие потоки/тесты не меняются).
    # Включение — осознанная эксплуатационная настройка (MC_ANTIVIRUS_ENABLED=true)
    # вместе с адресом реального clamd (см. app/services/antivirus.py).
    antivirus_enabled: bool = False
    antivirus_scanner: str = "clamd"  # clamd | icap | none (none = явный отказ от сканера)
    antivirus_clamd_host: str = "127.0.0.1"  # production clamd (INSTREAM, порт 3310)
    antivirus_clamd_port: int = 3310
    antivirus_icap_url: str = ""  # icap://host:port/service (если scanner=icap)
    antivirus_max_file_size: int = 100 * 1024 * 1024  # гейт размера конвейера
    antivirus_timeout_s: float = 10.0  # сокет-таймаут сканера
    # Fail-closed: сканер недоступен/ошибка → карантин (файл НЕ проходит).
    # False = осознанная политика fail-open: allow + WARN-событие (outage сканера
    # не останавливает документный контур; решение журналируется честно).
    antivirus_fail_closed: bool = True
    antivirus_quarantine_dir: str = str(BASE_DIR / "data" / "quarantine")  # карантин + av-journal.jsonl
    antivirus_mime_strict: bool = True  # имя файла ↔ магия содержимого обязаны совпадать
    # Archive-bomb guard (zip/OOXML): entries, суммарный uncompressed, ratio, глубина вложенности
    antivirus_zip_max_entries: int = 1000
    antivirus_zip_max_uncompressed_bytes: int = 1024 * 1024 * 1024  # 1GB
    antivirus_zip_max_ratio: int = 500   # 500:1
    antivirus_zip_max_depth: int = 3     # вложенных zip-уровней максимум

    # --- Mail circuit (W17 block C, R-08-064): глобальные дефолты почтового
    # контура. Конфиг ящика организации (integration configuration + encrypted
    # credentials) ПРИОРИТЕТЕН; эти значения — fallback, когда интеграция не
    # задаёт параметр. Секретов здесь нет: пароли — ТОЛЬКО в Fernet-шифрованных
    # credentials интеграции (ТЗ 8.49, 12.53).
    smtp_host: str = ""            # fallback SMTP-хост исходящей почты
    smtp_port: int = 587
    smtp_user: str = ""            # логин (пароль — только в encrypted credentials)
    smtp_use_tls: str = "starttls"  # ssl | starttls | none
    smtp_from_email: str = ""      # fallback адрес отправителя
    smtp_timeout_seconds: float = 12.0   # таймаут соединения/команды SMTP
    smtp_send_retries: int = 3     # попыток при transient-сбоях (сеть/таймаут/4xx)
    smtp_retry_backoff_seconds: float = 2.0  # база экспоненциальной паузы (1x, 2x, 4x)
    imap_host: str = ""            # fallback IMAP-хост входящей почты
    imap_port: int = 993
    imap_user: str = ""            # логин (пароль — только в encrypted credentials)
    imap_security: str = "ssl"     # ssl | starttls | none
    imap_fetch_limit: int = 20     # писем за один sync
    # last_uid tracking (W17): UID-курсор каждого ящика персистится в
    # integration.configuration["last_uid"] (per-mailbox, несекретный JSON) —
    # глобальной настройки не требуется, флаг отключения не предусмотрен.

    # --- Platform ---
    cors_origins: str = "*"
    feature_flags_default: str = (
        "ai_quote_builder:true,ai_assistant:true,handover_audit:true,automated_actions:false,"
        "supply_analytics:true,email_connector:false,demo_mode:true"
    )
    local_edition: bool = False  # True, когда работает локальная версия
    seed_demo_on_start: bool = True
    # W17-FINAL S5: отключение ЗАПЛАНИРОВАННОГО (scheduler first-tick) тяжёлого
    # обслуживания. Назначение — ТОЛЬКО изолированные тестовые контуры
    # (tests/isolated_backend.py): первый тик воркера по дизайну гонит full backup
    # («свежий бэкап сразу после развёртывания»), который на tempdir-SQLite
    # детерминированно сталкивается с процессингом стартового outbox
    # (busy-коллизия → retry backoff 60s → нестабильность наборов).
    # Продуктовые-suite'ы, проверяющие обслуживание, вызывают maintenance
    # ЯВНО через API (backup_selftest, e2e_p1_10, f2_*, kit_*) — флаг на них
    # не влияет. Production-контуры флаг не выставляют (default False).
    maintenance_scheduler_disabled: bool = False  # MC_MAINTENANCE_SCHEDULER_DISABLED

    # --- P1.6-1/3: режимы разработки (production запрещает оба) ---
    debug: bool = False          # MC_DEBUG=true — отладочный режим (production: fail-fast)
    allow_reload: bool = False   # MC_ALLOW_RELOAD=true — uvicorn --reload (production: fail-fast)

    # --- P1.6-5: пороги заполнения диска (%) — WARNING/CRITICAL/EMERGENCY ---
    disk_warning_pct: int = 80
    disk_critical_pct: int = 90
    disk_emergency_pct: int = 95

    # --- P1.6-4/5: backup ---
    # PERSISTENCE R2 (Этап 2) — ПРИОРИТЕТ настроек offsite (зафиксирован, см.
    # app/core/offsite.py):
    #   1) системное окружение: MODULCONTROL_BACKUP_OFFSITE_DIR / MC_BACKUP_OFFSITE_DIR /
    #      BACKUP_OFFSITE_DIR в os.environ;
    #   2) обычный параметр .env: backup_offsite_dir ниже (BASE_DIR/.env);
    #   3) устойчивый platform-fallback: durable_offsite_dir (/home/sync/modulcontrol-offsite),
    #      только если (1) и (2) не заданы И носитель прошёл контрольную запись+чтение;
    #   4) запасной режим: <data>/offsite-local со статусом DURABLE_OFFSITE_UNAVAILABLE —
    #      никакого ложного BACKUP_OK на эфемерном каталоге.
    # Путь резервирования не является секретом; секреты в исходники не зашиваются.
    backup_offsite_dir: str = "/home/z/my-project/offsite-backups"
    durable_offsite_dir: str = "/home/sync/modulcontrol-offsite"
    keep_full_backups: int = 2   # полные бэкапы (DB+files) — диск песочницы ограничен
    # W14 Block G (R-13-056): шифрование full-backup (Fernet). ПО УМОЛЧАНИЮ ВЫКЛЮЧЕНО —
    # включение не ломает существующий backup-конвейер (restore-скрипты читают
    # plaintext; зашифрованные артефакты читает maintenance_service.decrypt_full_backup).
    # Ключ — ТОЛЬКО из env (MC_BACKUP_ENCRYPTION_KEY), в исходники не зашивается.
    backup_encryption_key: str = ""
    # F2 (24.10.2026): официальная конфигурируемость ретенции offsite-копий.
    # Дефолт 2 == прежнее поведение (константа KEEP_OFFSITE в maintenance_service):
    # обратно совместимо. Переопределение — MODULCONTROL_KEEP_OFFSITE / MC_KEEP_OFFSITE
    # в окружении запуска окном обслуживания (защита существующих offsite-артефактов:
    # keep >= числа существующих файлов + 1 гарантирует, что новый backup не удалит
    # ни один прежний артефакт; ретенция удаляет только сверстанное превышение).
    keep_offsite: int = 2
    # PERSISTENCE R2 (Этап 3): автоматический полный recovery-kit.
    # Включение контролируемое: MC_KIT_AUTO_ENABLED=1 (или true в env) — только
    # после проверки безопасности; по умолчанию выключен (поэтапная активация).
    kit_auto_enabled: bool = False
    kit_auto_keep: int = 7       # ретенция автоматических поколений (Этап 4)

    @property
    def allowed_extensions(self) -> list[str]:
        return [e.strip().lower() for e in self.upload_allowed_extensions.split(",") if e.strip()]

    @property
    def feature_flags(self) -> dict[str, bool]:
        result: dict[str, bool] = {}
        for pair in self.feature_flags_default.split(","):
            if ":" in pair:
                k, v = pair.split(":", 1)
                result[k.strip()] = v.strip().lower() in ("1", "true", "yes", "on")
        return result

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def document_link_key(self) -> str:
        """W1-2/DEF-015: действующий ключ подписи файловых ссылок.

        Явный env (MODULCONTROL_DOCUMENT_LINK_SECRET / MC_DOCUMENT_LINK_SECRET)
        приоритетен; иначе — детерминированный derive от jwt_secret с домен-
        разделителем (НЕ сам jwt_secret: подпись ссылок ≠ подпись токенов).
        """
        if self.document_link_secret:
            return self.document_link_secret
        import hashlib
        import hmac as _hmac

        return _hmac.new(
            self.jwt_secret.encode(), b"modulcontrol:document-links:v2", hashlib.sha256
        ).hexdigest()

    def validate_production_security(self) -> None:
        """P1-7 fail-fast при production-старте с небезопасной конфигурацией.

        Проверяется РЕАЛЬНАЯ конфигурация (env), а не «наличие middleware»:
        - JWT secret изменён относительно дефолта;
        - отдельный Fernet key задан (MC_FERNET_KEY);
        - demo-seed выключен;
        - CORS — явный allowlist (не «*»);
        - W18-HARDENING (аудит 2026-12): антивирусный конвейер включён
          (antivirus_enabled), сканер реальный (не «none») и fail-closed."""
        if self.environment != "production":
            return
        problems: list[str] = []
        if not self.jwt_secret or self.jwt_secret == "change-me-in-production-modulcontrol":
            problems.append("MC_JWT_SECRET не задан (пустой или дефолтный секрет)")
        if not self.fernet_key:
            problems.append("MC_FERNET_KEY не задан (шифрование секретов derive'ится от JWT secret)")
        if self.seed_demo_on_start:
            problems.append("MODULCONTROL_SEED_DEMO_ON_START=true (demo-данные в production)")
        if self.cors_origins.strip() == "*":
            problems.append("MODULCONTROL_CORS_ORIGINS='*' (требуется явный allowlist)")
        # P1.6-3: отладочные режимы в production запрещены (не «код поддерживает» ≠ «production-ready»)
        if self.debug:
            problems.append("MC_DEBUG=true запрещён в production")
        if self.allow_reload:
            problems.append("MC_ALLOW_RELOAD=true (uvicorn --reload) запрещён в production")
        # W18-HARDENING (аудит 2026-12): обязательный AV-конвейер в production.
        # antivirus_enabled=False — политика демо/локальной сборки; production
        # без включённого конвейера, реального сканера и fail-closed не
        # запускается (единый security pipeline на ВСЕХ путях загрузки,
        # включая presigned — см. app/api/v1/documents.py upload_file_presigned).
        if not self.antivirus_enabled:
            problems.append("MODULCONTROL_ANTIVIRUS_ENABLED=false (в production антивирусный конвейер обязателен)")
        if (self.antivirus_scanner or "").strip().lower() == "none":
            problems.append("MODULCONTROL_ANTIVIRUS_SCANNER='none' (в production требуется clamd или ICAP)")
        if not self.antivirus_fail_closed:
            problems.append("MODULCONTROL_ANTIVIRUS_FAIL_CLOSED=false (fail-open при недоступности сканера недопустим в production)")
        if problems:
            raise RuntimeError("Production security check (P1-7/P1.6-3) провален: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    overrides = {k: v for k, v in os.environ.items() if k.startswith(("MODULCONTROL_", "MC_"))}
    renamed = {k.replace("MODULCONTROL_", "").replace("MC_", "").lower(): v for k, v in overrides.items()}
    return Settings(**renamed)


settings = get_settings()

# Директории данных
DATA_DIR = BASE_DIR / "data"
STORAGE_DIR = Path(settings.storage_dir)
DATA_DIR.mkdir(parents=True, exist_ok=True)
STORAGE_DIR.mkdir(parents=True, exist_ok=True)
