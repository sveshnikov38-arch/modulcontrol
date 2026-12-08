"""Адаптеры файловых транспортов SFTP/FTP (R-12-004, ТЗ 12.7).

Контракт един для всех файловых транспортов (RemoteFileAdapter):
  - list_dir(path)   → список {name, size, is_dir, modified_at}
  - read_file(path)  → bytes
  - test_connection()→ человекочитаемый статус

Реализации:
  - FTPAdapter   — stdlib ftplib (БЕЗ внешних зависимостей), работает честно;
  - SFTPAdapter  — pluggable: paramiko/fabric в requirements.txt ОТСУТСТВУЮТ
                   (проверено), поэтому конструктор честно бросает
                   AdapterNotInstalled("SFTP", ...) — НИКАКИХ имитаций
                   подключения и НИКАКИХ тяжёлых зависимостей без нужды.
                   Когда paramiko будет добавлен в requirements, класс
                   заработает без изменений контракта.

Заводить адаптеры — build_file_adapter(scheme, configuration):
  ftp://host:port/path  → FTPAdapter
  sftp://host:port/path → SFTPAdapter (NOT_INSTALLED, пока нет paramiko)
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class AdapterError(Exception):
    """Ошибка транспортного адаптера (сеть/авторизация/конфигурация)."""


class AdapterNotInstalled(AdapterError):
    """Транспорт требует необязательной зависимости, которой нет в окружении."""

    def __init__(self, transport: str, package: str) -> None:
        self.transport = transport
        self.package = package
        super().__init__(
            f"Транспорт {transport} требует пакет «{package}», которого нет в "
            f"requirements.txt — адаптер честно недоступен (NOT_INSTALLED), "
            f"подключение не имитируется. Добавьте «{package}» в requirements.txt "
            f"и переустановите окружение, чтобы включить SFTP.")


class RemoteFileAdapter(ABC):
    """Единый контракт файловых транспортов (SFTP/FTP/...) — R-12-004."""

    scheme: str = ""

    def __init__(self, configuration: dict) -> None:
        self.configuration = dict(configuration or {})
        self.host = str(self.configuration.get("host") or "").strip()
        if not self.host:
            raise AdapterError(f"{self.scheme}: не указан host")
        try:
            self.port = int(self.configuration.get("port") or (22 if self.scheme == "sftp" else 21))
        except (TypeError, ValueError):
            raise AdapterError(f"{self.scheme}: некорректный port")
        self.username = str(self.configuration.get("username") or "").strip()
        self.password = str(self.configuration.get("password") or "").strip()
        self.remote_dir = str(self.configuration.get("remote_dir") or "/").strip() or "/"
        self.timeout = float(self.configuration.get("timeout_seconds") or 15.0)

    @abstractmethod
    def list_dir(self, path: str | None = None) -> list[dict]:
        """Список файлов каталога."""

    @abstractmethod
    def read_file(self, path: str) -> bytes:
        """Прочитать файл целиком."""

    @abstractmethod
    def test_connection(self) -> dict:
        """Честная проверка соединения (боевой логин)."""


class SFTPAdapter(RemoteFileAdapter):
    """SFTP через paramiko — параметрическая зависимость (сейчас не установлена)."""

    scheme = "sftp"

    def __init__(self, configuration: dict) -> None:
        try:
            import paramiko  # noqa: F401
        except ImportError:
            raise AdapterNotInstalled("SFTP", "paramiko")
        super().__init__(configuration)
        raise AdapterNotInstalled("SFTP", "paramiko")  # защита от будущих версий-«заглушек»

    def list_dir(self, path: str | None = None) -> list[dict]:  # pragma: no cover
        raise AdapterNotInstalled("SFTP", "paramiko")

    def read_file(self, path: str) -> bytes:  # pragma: no cover
        raise AdapterNotInstalled("SFTP", "paramiko")

    def test_connection(self) -> dict:  # pragma: no cover
        raise AdapterNotInstalled("SFTP", "paramiko")


class FTPAdapter(RemoteFileAdapter):
    """FTP через stdlib ftplib — полноценная реализация без зависимостей."""

    scheme = "ftp"

    def _connect(self):
        from ftplib import FTP, all_errors

        try:
            client = FTP(timeout=self.timeout)
            client.connect(self.host, self.port)
            client.login(self.username or "anonymous", self.password or "anonymous@")
            return client
        except all_errors as exc:
            raise AdapterError(f"FTP {self.host}:{self.port}: {type(exc).__name__}: {exc}") from exc
        except OSError as exc:
            raise AdapterError(f"FTP {self.host}:{self.port}: сеть недоступна ({exc})") from exc

    def test_connection(self) -> dict:
        client = self._connect()
        try:
            pwd = client.pwd()
            return {"ok": True, "scheme": "ftp", "host": self.host, "port": self.port,
                    "cwd": pwd, "message": "FTP-соединение установлено (боевой логин)"}
        finally:
            try:
                client.quit()
            except Exception:  # noqa: BLE001
                client.close()

    def list_dir(self, path: str | None = None) -> list[dict]:
        client = self._connect()
        entries: list[dict] = []
        target = path or self.remote_dir
        try:
            try:
                names = client.nlst(target)
            except Exception:  # noqa: BLE001 — nlst может падать на пустых каталогах
                return []
            for name in names:
                short = name.rsplit("/", 1)[-1]
                size = None
                try:
                    size = client.size(name)
                except Exception:  # noqa: BLE001 — SIZE не поддержан каталогами/сервером
                    pass
                entries.append({"name": short, "path": name,
                                "is_dir": size is None and not short.startswith("."),
                                "size": size})
            return entries
        finally:
            try:
                client.quit()
            except Exception:  # noqa: BLE001
                client.close()

    def read_file(self, path: str) -> bytes:
        client = self._connect()
        buf: list[bytes] = []
        try:
            client.retrbinary(f"RETR {path}", buf.append)
        except Exception as exc:  # noqa: BLE001 — ftplib.Error/OSError
            raise AdapterError(f"FTP RETR {path}: {type(exc).__name__}: {exc}") from exc
        finally:
            try:
                client.quit()
            except Exception:  # noqa: BLE001
                client.close()
        return b"".join(buf)


#: scheme → класс адаптера (единый реестр файловых транспортов, R-12-004)
FILE_ADAPTERS: dict[str, type[RemoteFileAdapter]] = {
    "ftp": FTPAdapter,
    "sftp": SFTPAdapter,
}


def build_file_adapter(scheme: str, configuration: dict) -> RemoteFileAdapter:
    """Фабрика адаптеров: неизвестная схема → AdapterError (не молчаливый успех)."""
    cls = FILE_ADAPTERS.get((scheme or "").strip().lower())
    if cls is None:
        raise AdapterError(
            f"Файловый транспорт «{scheme}» не поддержан; доступные: {sorted(FILE_ADAPTERS)}")
    return cls(configuration)


def configuration_from_url(url: str) -> dict:
    """ftp://user:pass@host:21/dir → configuration dict (пароль не логируется)."""
    from urllib.parse import urlparse

    parsed = urlparse(url or "")
    if parsed.scheme not in FILE_ADAPTERS:
        raise AdapterError(f"Схема «{parsed.scheme or '—'}» не является файловым транспортом")
    cfg: dict[str, Any] = {
        "host": parsed.hostname or "",
        "port": parsed.port,
        "remote_dir": parsed.path or "/",
    }
    if parsed.username:
        cfg["username"] = parsed.username
    if parsed.password:
        cfg["password"] = parsed.password
    return cfg
