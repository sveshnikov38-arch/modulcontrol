"""Хранилище файлов: local (по умолчанию) + S3-адаптер; приватные бакеты + подписанные URL (ТЗ 3.12, 8.46-8.47, 13.25-13.26)."""
from __future__ import annotations

import hashlib
import mimetypes
from abc import ABC, abstractmethod
from pathlib import Path

from app.core.config import STORAGE_DIR, settings


class StorageAdapter(ABC):
    @abstractmethod
    async def save(self, key: str, data: bytes) -> None: ...
    @abstractmethod
    async def read(self, key: str) -> bytes: ...
    @abstractmethod
    async def delete(self, key: str) -> None: ...
    @abstractmethod
    async def exists(self, key: str) -> bool: ...
    @abstractmethod
    async def signed_url(self, key: str, ttl_seconds: int | None = None,
                         *, org_id: str = "", user_id: str = "") -> str: ...

    def presign_upload_url(self, key: str, ttl_seconds: int | None = None) -> dict:
        """Presigned UPLOAD (R-05-026 / ТЗ 5.26): {} — использовать внутренний
        подписанный endpoint (/documents/upload-file/{vid}); S3 отдаёт нативный
        presigned PUT (переопределяет метод)."""
        return {}

    def is_local(self) -> bool:
        return False


def internal_signed_url(key: str, ttl_seconds: int | None = None,
                        *, org_id: str = "", user_id: str = "") -> str:
    """Внутренняя подписанная HMAC-ссылка (тот же ключ document_link_key, что
    у download; payload домен-разделён префиксом — W1-2/DEF-015 паттерн)."""
    import hashlib
    import hmac
    import time
    from urllib.parse import quote

    ttl = ttl_seconds or settings.signed_url_ttl_seconds
    exp = int(time.time()) + ttl
    payload = f"{org_id}:{user_id}:{key}:{exp}"
    sig = hmac.new(settings.document_link_key.encode(), payload.encode(), hashlib.sha256).hexdigest()[:32]
    return (f"/api/v1/documents/files/{key}?expires={exp}&signature={sig}"
            f"&org={quote(org_id)}&uid={quote(user_id)}")


# --- W9 W2: Storage Integrity — верифицированное чтение (Addendum R2 §2.2, §6 задания) ---

class StorageFileNotFound(FileNotFoundError):
    """Файл отсутствует в хранилище (HTTP-слой маппит в 404 DOCUMENT_FILE_MISSING;
    traceback наружу не отдаётся)."""


class StorageIntegrityError(Exception):
    """Фактические байты не соответствуют заявленным (HTTP-слой: 409
    DOCUMENT_FILE_CORRUPTED + security_event FILE_INTEGRITY_VIOLATION; байты
    НЕ отдаются — fail-closed)."""

    def __init__(self, *, key: str, expected_sha256: str | None,
                 actual_sha256: str, expected_size: int | None, actual_size: int):
        super().__init__(
            f"Storage integrity mismatch for {key}: sha "
            f"{(expected_sha256 or 'None')[:12]} != {actual_sha256[:12]}")
        self.key = key
        self.expected_sha256 = expected_sha256
        self.actual_sha256 = actual_sha256
        self.expected_size = expected_size
        self.actual_size = actual_size


class StorageReadError(Exception):
    """OSError при чтении хранилища (права/IO). Наружу — 500 без деталей FS."""


def _resolve_read_path(key: str) -> Path:
    """Путь для ЧТЕНИЯ без side effects.

    W9 W2 (§6 задания): GET-download не создаёт каталоги — в отличие от
    LocalStorage._path() (пишущий контракт), путь только нормализуется и
    резолвится. Нормализация та же, что у _path (traversal-защита):
    '..' → '_', '\\' → '/', ведущие '/' срезаются."""
    safe = key.replace("..", "_").replace("\\", "/").lstrip("/")
    return STORAGE_DIR / safe


_CHUNK_SIZE = 64 * 1024


def read_verified_sync(key: str, expected_sha256: str | None, expected_size: int | None) -> bytes:
    """read_verified(): потоковая SHA-256 сверка ДО выдачи байтов (fail-closed).

    Контракт (W9 W2):
      - файл читается потоково чанками (64 KiB), SHA-256 считается на лету
        (не через read_bytes целиком);
      - фактический размер сверяется с ожидаемым;
      - FileNotFoundError → StorageFileNotFound (→ 404);
      - OSError (кроме FileNotFoundError) → StorageReadError (→ 500 без деталей);
      - mismatch SHA/размера → StorageIntegrityError (→ 409; байты не выдаются);
      - НЕТ side effects: каталоги не создаются, файл не пишется.

    Возвращает проверенные байты (файлы контура ограничены upload_max_bytes;
    полный стриминг наружу — после двухпроходной схемы, вне скоупа W2).
    """
    path = _resolve_read_path(key)
    hasher = hashlib.sha256()
    chunks: list[bytes] = []
    size = 0
    try:
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(_CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
                chunks.append(chunk)
                size += len(chunk)
    except FileNotFoundError as exc:
        raise StorageFileNotFound(key) from exc
    except OSError as exc:
        raise StorageReadError(f"storage read failed: {type(exc).__name__}") from exc
    actual_sha = hasher.hexdigest()
    if expected_sha256 is not None and actual_sha != expected_sha256:
        raise StorageIntegrityError(key=key, expected_sha256=expected_sha256,
                                    actual_sha256=actual_sha,
                                    expected_size=expected_size, actual_size=size)
    if expected_size is not None and size != expected_size:
        raise StorageIntegrityError(key=key, expected_sha256=expected_sha256,
                                    actual_sha256=actual_sha,
                                    expected_size=expected_size, actual_size=size)
    return b"".join(chunks)


async def read_verified(key: str, expected_sha256: str | None, expected_size: int | None) -> bytes:
    """Async-обёртка read_verified (disk IO — в executor, не блокирует loop)."""
    import asyncio

    return await asyncio.to_thread(read_verified_sync, key, expected_sha256, expected_size)


class LocalStorage(StorageAdapter):
    """Локальное хранилище: та же контрактная поверхность, что S3 (ADR-005)."""

    def _path(self, key: str) -> Path:
        safe = key.replace("..", "_").replace("\\", "/").lstrip("/")
        path = STORAGE_DIR / safe
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    async def save(self, key: str, data: bytes) -> None:
        self._path(key).write_bytes(data)

    async def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    async def delete(self, key: str) -> None:
        p = self._path(key)
        if p.exists():
            p.unlink()

    async def exists(self, key: str) -> bool:
        return self._path(key).exists()

    async def signed_url(self, key: str, ttl_seconds: int | None = None,
                         *, org_id: str = "", user_id: str = "") -> str:
        """Подписанный URL с HMAC + TTL (ТЗ 13.25-13.26).

        W1-2/DEF-015 (GAP-043):
        - подпись ОТДЕЛЬНЫМ ключом (settings.document_link_key, не jwt_secret);
        - payload связывает org + user: подмена любого параметра = неверная подпись;
        - старый формат (без org/uid) не проходит проверку serve_file — ссылки
          инвалидируются планово (TTL 600 с, окно разрыва минутное, см. отчёт W1-2).
        """
        import hashlib
        import hmac
        import time

        ttl = ttl_seconds or settings.signed_url_ttl_seconds
        exp = int(time.time()) + ttl
        payload = f"{org_id}:{user_id}:{key}:{exp}"
        sig = hmac.new(settings.document_link_key.encode(), payload.encode(), hashlib.sha256).hexdigest()[:32]
        from urllib.parse import quote

        return (f"/api/v1/documents/files/{key}?expires={exp}&signature={sig}"
                f"&org={quote(org_id)}&uid={quote(user_id)}")

    def is_local(self) -> bool:
        return True


class S3Storage(StorageAdapter):
    """S3-compatible хранилище (MinIO/AWS). Используется в облачном/deploy-режиме."""

    def __init__(self) -> None:
        import boto3  # опциональная зависимость

        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url or None,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
        )
        self.bucket = settings.s3_bucket

    async def save(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data)

    async def read(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    async def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    async def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    async def signed_url(self, key: str, ttl_seconds: int | None = None,
                         *, org_id: str = "", user_id: str = "") -> str:
        # S3 presigned URL несёт собственную подпись S3 (org/user-привязка
        # обеспечивается серверной проверкой serve_file — W1-2/DEF-015).
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=ttl_seconds or settings.signed_url_ttl_seconds,
        )

    def presign_upload_url(self, key: str, ttl_seconds: int | None = None) -> dict:
        return {"method": "PUT", "url": self.client.generate_presigned_url(
            "put_object", Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=ttl_seconds or settings.signed_url_ttl_seconds)}


# --- W16-B (R-12-035, ТЗ 12.38): WebDAV / SharePoint / Google Drive / OneDrive ---
# Единый StorageAdapter-контракт (save/read/delete/exists/signed_url); конфиг —
# settings.storage_remote_config (JSON). Живой обмен требует внешних credentials
# (matrix W13 §4): без них адаптеры дают честные ошибки сети/авторизации.
# Тесты инжектируют httpx.MockTransport (живые вызовы не имитируются в проде).

class _HttpRemoteStorage(StorageAdapter):
    """База удалённых HTTP-хранилищ: config из storage_remote_config."""

    name = "remote"

    def __init__(self, config: dict | None = None, transport=None) -> None:
        self.config = config or {}
        self._transport = transport

    def _base_url(self) -> str:
        return (self.config.get("base_url") or "").rstrip("/")

    def _client(self) -> "httpx.AsyncClient":
        import httpx

        auth = None
        if self.config.get("username") is not None or self.config.get("password") is not None:
            auth = httpx.BasicAuth(self.config.get("username") or "",
                                   self.config.get("password") or "")
        return httpx.AsyncClient(timeout=30.0, auth=auth, transport=self._transport,
                                 follow_redirects=True)

    async def _request(self, method: str, url: str, **kw):
        async with self._client() as client:
            resp = await client.request(method, url, **kw)
        if resp.status_code == 404:
            raise StorageFileNotFound(url)
        resp.raise_for_status()
        return resp

    async def signed_url(self, key: str, ttl_seconds: int | None = None,
                         *, org_id: str = "", user_id: str = "") -> str:
        # у удалённых HTTP-хранилищ нативных presigned GET нет: файлы отдаются
        # только через внутренний HMAC-гейт serve_file (org+uid привязка, TTL)
        return internal_signed_url(key, ttl_seconds, org_id=org_id, user_id=user_id)


class WebDAVStorage(_HttpRemoteStorage):
    """WebDAV (ТЗ 12.38): PROPFIND/GET/PUT/DELETE + Basic auth."""

    name = "webdav"

    def _url(self, key: str) -> str:
        safe = key.replace("..", "_").replace("\\", "/").lstrip("/")
        return f"{self._base_url()}/{safe}"

    async def save(self, key: str, data: bytes) -> None:
        await self._request("PUT", self._url(key), content=data)

    async def read(self, key: str) -> bytes:
        resp = await self._request("GET", self._url(key))
        return resp.content

    async def delete(self, key: str) -> None:
        await self._request("DELETE", self._url(key))

    async def exists(self, key: str) -> bool:
        try:
            await self._request("PROPFIND", self._url(key),
                                headers={"Depth": "0"})
            return True
        except (StorageFileNotFound, Exception):  # noqa: BLE001 — 404/сеть → нет файла
            return False


class _GraphDriveStorage(_HttpRemoteStorage):
    """База Microsoft Graph drive-хранилищ (SharePoint/OneDrive)."""

    GRAPH = "https://graph.microsoft.com/v1.0"

    async def _access_token(self) -> str:
        tenant = self.config.get("tenant_id") or "common"
        token_url = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
        if self.config.get("refresh_token"):
            # delegated flow (OneDrive личный)
            data = {"client_id": self.config.get("client_id") or "",
                    "refresh_token": self.config["refresh_token"],
                    "grant_type": "refresh_token",
                    "scope": "Files.ReadWrite offline_access"}
        else:
            # application flow (SharePoint app-only)
            data = {"client_id": self.config.get("client_id") or "",
                    "client_secret": self.config.get("client_secret") or "",
                    "grant_type": "client_credentials",
                    "scope": "https://graph.microsoft.com/.default"}
        resp = await self._request("POST", token_url, data=data)
        return resp.json().get("access_token", "")

    async def _drive_id(self, token: str) -> str:
        if self.config.get("drive_id"):
            return self.config["drive_id"]
        async with self._client() as client:
            r = await client.get(f"{self.GRAPH}/me/drive",
                                 headers={"Authorization": f"Bearer {token}"})
        r.raise_for_status()
        return r.json().get("id", "")

    async def save(self, key: str, data: bytes) -> None:
        token = await self._access_token()
        drive = await self._drive_id(token)
        await self._request("PUT", f"{self.GRAPH}/drives/{drive}/root:/{key}:/content",
                            content=data, headers={"Authorization": f"Bearer {token}"})

    async def read(self, key: str) -> bytes:
        token = await self._access_token()
        drive = await self._drive_id(token)
        resp = await self._request("GET", f"{self.GRAPH}/drives/{drive}/root:/{key}:/content",
                                   headers={"Authorization": f"Bearer {token}"})
        return resp.content

    async def delete(self, key: str) -> None:
        token = await self._access_token()
        drive = await self._drive_id(token)
        await self._request("DELETE", f"{self.GRAPH}/drives/{drive}/root:/{key}:",
                            headers={"Authorization": f"Bearer {token}"})

    async def exists(self, key: str) -> bool:
        try:
            token = await self._access_token()
            drive = await self._drive_id(token)
            await self._request("GET", f"{self.GRAPH}/drives/{drive}/root:/{key}:",
                                headers={"Authorization": f"Bearer {token}"})
            return True
        except Exception:  # noqa: BLE001 — 404/токен/сеть → файла нет
            return False


class SharePointStorage(_GraphDriveStorage):
    """SharePoint Online через Microsoft Graph (drive сайта)."""
    name = "sharepoint"


class OneDriveStorage(_GraphDriveStorage):
    """OneDrive через Microsoft Graph (delegated refresh_token)."""
    name = "onedrive"


class GDriveStorage(_HttpRemoteStorage):
    """Google Drive API v3 (refresh_token, uploadType=multipart)."""

    name = "gdrive"
    TOKEN = "https://oauth2.googleapis.com/token"
    API = "https://www.googleapis.com/drive/v3"
    UPLOAD = "https://www.googleapis.com/upload/drive/v3"

    async def _access_token(self) -> str:
        resp = await self._request("POST", self.TOKEN, data={
            "client_id": self.config.get("client_id") or "",
            "client_secret": self.config.get("client_secret") or "",
            "refresh_token": self.config.get("refresh_token") or "",
            "grant_type": "refresh_token"})
        return resp.json().get("access_token", "")

    async def _file_id(self, token: str, key: str) -> str | None:
        params = {"q": f"name = '{key}' and trashed = false", "fields": "files(id,name)",
                  "pageSize": "10"}
        async with self._client() as client:
            r = await client.get(f"{self.API}/files", params=params,
                                 headers={"Authorization": f"Bearer {token}"})
        r.raise_for_status()
        files = r.json().get("files") or []
        return files[0]["id"] if files else None

    async def save(self, key: str, data: bytes) -> None:
        token = await self._access_token()
        existing = await self._file_id(token, key)
        boundary = "mc-w16-gdrive-boundary"
        meta = b'{"name": "' + key.encode() + b'"}'
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                .encode() + meta +
                f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n".encode()
                + data + f"\r\n--{boundary}--".encode())
        if existing:
            await self._request("PATCH", f"{self.UPLOAD}/files/{existing}?uploadType=multipart",
                                content=body,
                                headers={"Authorization": f"Bearer {token}",
                                         "Content-Type": f"multipart/related; boundary={boundary}"})
        else:
            await self._request("POST", f"{self.UPLOAD}/files?uploadType=multipart",
                                content=body,
                                headers={"Authorization": f"Bearer {token}",
                                         "Content-Type": f"multipart/related; boundary={boundary}"})

    async def read(self, key: str) -> bytes:
        token = await self._access_token()
        file_id = await self._file_id(token, key)
        if not file_id:
            raise StorageFileNotFound(key)
        resp = await self._request("GET", f"{self.API}/files/{file_id}?alt=media",
                                   headers={"Authorization": f"Bearer {token}"})
        return resp.content

    async def delete(self, key: str) -> None:
        token = await self._access_token()
        file_id = await self._file_id(token, key)
        if file_id:
            await self._request("DELETE", f"{self.API}/files/{file_id}",
                                headers={"Authorization": f"Bearer {token}"})

    async def exists(self, key: str) -> bool:
        try:
            token = await self._access_token()
            return bool(await self._file_id(token, key))
        except Exception:  # noqa: BLE001
            return False


REMOTE_STORAGE_BACKENDS = {
    "webdav": WebDAVStorage,
    "sharepoint": SharePointStorage,
    "gdrive": GDriveStorage,
    "onedrive": OneDriveStorage,
}


def parse_remote_config() -> dict:
    import json as _json

    raw = (settings.storage_remote_config or "").strip()
    if not raw:
        return {}
    try:
        parsed = _json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


_storage: StorageAdapter | None = None


def get_storage() -> StorageAdapter:
    global _storage
    if _storage is None:
        backend = (settings.storage_backend or "local").lower()
        if backend == "s3":
            _storage = S3Storage()
        elif backend in REMOTE_STORAGE_BACKENDS:
            _storage = REMOTE_STORAGE_BACKENDS[backend](parse_remote_config())
        else:
            _storage = LocalStorage()
    return _storage


def reset_storage() -> None:
    """Сброс singleton (тесты: смена backend/config между кейсами)."""
    global _storage
    _storage = None


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def guess_mime(file_name: str) -> str:
    return mimetypes.guess_type(file_name)[0] or "application/octet-stream"
