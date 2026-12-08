"""Import Parsers: недостающие внутренние механизмы интеграций (W15-E).

R-12-004 (ТЗ 12.7 Integration Types): матрица транспортов REST/Webhooks/SMTP/
IMAP/CSV/XLSX/JSON была уже реализована; здесь добавлены НЕДОСТАЮЩИЕ
внутренние механизмы и их ЕДИНЫЙ РЕЕСТР:

  - XML-парсер            (xml_parser) — xml.etree + fail-closed XXE-защита
                            (defusedxml в requirements отсутствует);
  - EDI-парсер            (edi_parser) — UN/EDIFACT и ANSI X12 минимальные:
                            сегменты/элементы → структуры → записи прайса;
  - SFTP/FTP-адаптеры     (remote_adapters) — единый контракт RemoteFileAdapter;
                            FTP — stdlib (полноценный); SFTP — pluggable с
                            честной ошибкой NOT_INSTALLED (paramiko не в
                            requirements, тяжёлые зависимости не добавляем);
  - Email MIME normalizer (email_mime) — MIME → InboundMessage + extractor
                            вложений + дедуп Message-ID (R-08-019);
  - Supplier импорт       (supplier_import) — XML/EDI → Equipment/SupplierOffer/
                            SupplierPriceHistory + отчёт created/updated/skipped
                            (R-08-029).

FORMAT_REGISTRY — единая точка «формат → парсер» для импорт-движка и API.
"""
from __future__ import annotations

from app.services.import_parsers import (edi_parser, email_mime, remote_adapters,
                                         supplier_import, xml_parser)
from app.services.import_parsers.edi_parser import parse_edi, parse_edifact, parse_x12
from app.services.import_parsers.email_mime import ingest_mime_email, normalize_mime
from app.services.import_parsers.remote_adapters import (
    AdapterError,
    AdapterNotInstalled,
    FILE_ADAPTERS,
    RemoteFileAdapter,
    build_file_adapter,
    configuration_from_url,
)
from app.services.import_parsers.supplier_import import (
    import_supplier_file,
    parse_supplier_file,
    validate_row,
)
from app.services.import_parsers.xml_parser import parse_xml_records

__all__ = [
    # реестр
    "FORMAT_REGISTRY", "TRANSPORT_MATRIX",
    # XML (R-12-004)
    "parse_xml_records", "xml_parser",
    # EDI (R-12-004)
    "parse_edi", "parse_edifact", "parse_x12", "edi_parser",
    # файловые транспорты (R-12-004)
    "RemoteFileAdapter", "build_file_adapter", "FILE_ADAPTERS",
    "AdapterError", "AdapterNotInstalled", "configuration_from_url",
    "remote_adapters",
    # email (R-08-019)
    "normalize_mime", "ingest_mime_email", "email_mime",
    # supplier импорт (R-08-029)
    "parse_supplier_file", "import_supplier_file", "validate_row",
    "supplier_import",
]

#: формат → парсер (единый реестр; XLSX/CSV/JSON обрабатывает существующий
#: импорт-движок api/v1/integrations.py:610 — здесь они помечены engine=import)
FORMAT_REGISTRY: dict[str, dict] = {
    "XML": {"parser": "xml_parser", "module": xml_parser, "engine": "import_parsers",
            "status": "ACTIVE", "note": "xml.etree + fail-closed XXE-защита (R-12-004)"},
    "EDIFACT": {"parser": "edi_parser", "module": edi_parser, "engine": "import_parsers",
                "status": "ACTIVE", "note": "UN/EDIFACT сегменты→записи (R-12-004)"},
    "X12": {"parser": "edi_parser", "module": edi_parser, "engine": "import_parsers",
            "status": "ACTIVE", "note": "ANSI X12 850/846 сегменты→записи (R-12-004)"},
    "CSV": {"parser": None, "module": None, "engine": "import_engine",
            "status": "ACTIVE", "note": "существующий импорт-движок (POST /imports)"},
    "XLSX": {"parser": None, "module": None, "engine": "import_engine",
             "status": "ACTIVE", "note": "существующий импорт-движок (openpyxl)"},
    "JSON": {"parser": None, "module": None, "engine": "import_engine",
             "status": "ACTIVE", "note": "существующий импорт-движок (R-08-037)"},
    "MIME": {"parser": "email_mime", "module": email_mime, "engine": "import_parsers",
             "status": "ACTIVE", "note": ".eml → InboundMessage + вложения (R-08-019)"},
    "SFTP": {"parser": "remote_adapters", "module": remote_adapters,
             "engine": "import_parsers", "status": "NOT_INSTALLED",
             "note": "pluggable-адаптер; paramiko отсутствует в requirements — честная "
                     "ошибка NOT_INSTALLED, подключение не имитируется"},
    "FTP": {"parser": "remote_adapters", "module": remote_adapters,
            "engine": "import_parsers", "status": "ACTIVE",
            "note": "stdlib ftplib, полноценный адаптер (R-12-004)"},
}

#: матрица транспортов ТЗ 12.7 (Integration Types) со СТАТУСОМ реализации.
#: REST/Webhooks/SMTP/IMAP/CSV/XLSX/JSON — были уже (connectors.py, import engine);
#: XML/EDIFACT/X12/SFTP/FTP — добавлены W15-E; остальное — честный declared.
TRANSPORT_MATRIX: dict[str, dict] = {
    "REST": {"status": "ACTIVE", "implemented_by": "services/connectors.py",
             "providers": ["bitrix24", "amocrm", "1c", "moysklad", "supplier_api"],
             "note": "живые HTTP-адаптеры (ТЗ 8.31-8.32)"},
    "GraphQL": {"status": "DECLARED", "implemented_by": None, "providers": [],
                "note": "заявлен ТЗ 12.7; внешних систем-провайдеров нет (честно)"},
    "SOAP": {"status": "DECLARED", "implemented_by": None, "providers": [],
             "note": "заявлен ТЗ 12.7; контур закрыт инфраструктурой"},
    "Webhooks": {"status": "ACTIVE", "implemented_by": "services/webhooks.py",
                 "providers": ["webhook_endpoints", "incoming_webhooks"],
                 "note": "входящие (HMAC/nonce/rate limit) + исходящие (retry→DLQ)"},
    "WebSocket": {"status": "DECLARED", "implemented_by": "api/v1/realtime.py",
                  "providers": ["realtime"], "note": "внутренний realtime; внешние WS — declared"},
    "SMTP": {"status": "ACTIVE", "implemented_by": "services/connectors.py (smtp_send_sync)",
             "providers": ["mailbox"], "note": "исходящая почта организации"},
    "IMAP": {"status": "ACTIVE", "implemented_by": "services/connectors.py (fetch_imap_emails)",
             "providers": ["email_imap"], "note": "входящая почта (UNSEEN → EmailMessage)"},
    "POP3": {"status": "DECLARED", "implemented_by": None, "providers": [],
             "note": "заявлен ТЗ 12.7; IMAP покрывает сценарий — POP3 не реализован"},
    "SFTP": {"status": "NOT_INSTALLED", "implemented_by": "services/import_parsers/remote_adapters",
             "providers": ["supplier_sftp"],
             "note": "контракт RemoteFileAdapter готов; paramiko НЕ в requirements → "
                     "честная ошибка NOT_INSTALLED (тяжёлые зависимости не добавляем)"},
    "FTP": {"status": "ACTIVE", "implemented_by": "services/import_parsers/remote_adapters",
            "providers": ["supplier_ftp"], "note": "stdlib ftplib, без зависимостей"},
    "CSV": {"status": "ACTIVE", "implemented_by": "api/v1/integrations.py (POST /imports)",
            "providers": ["supplier_csv"], "note": "импорт-движок"},
    "XLSX": {"status": "ACTIVE", "implemented_by": "api/v1/integrations.py (POST /imports)",
             "providers": ["supplier_excel"], "note": "импорт-движок (openpyxl)"},
    "JSON": {"status": "ACTIVE", "implemented_by": "api/v1/integrations.py (POST /imports)",
             "providers": ["supplier_api"], "note": "импорт-движок (R-08-037)"},
    "XML": {"status": "ACTIVE", "implemented_by": "services/import_parsers/xml_parser",
            "providers": ["supplier_xml"],
            "note": "W15-E: xml.etree + XXE-защита (defusedxml не в requirements)"},
    "EDIFACT": {"status": "ACTIVE", "implemented_by": "services/import_parsers/edi_parser",
                "providers": ["supplier_edi"], "note": "W15-E: минимальный UN/EDIFACT"},
    "X12": {"status": "ACTIVE", "implemented_by": "services/import_parsers/edi_parser",
            "providers": ["supplier_edi"], "note": "W15-E: минимальный ANSI X12"},
    "PDF": {"status": "DECLARED", "implemented_by": None, "providers": [],
            "note": "R-08-037: честный 415 — конвертера PDF в контуре нет"},
    "Manual Upload": {"status": "ACTIVE", "implemented_by": "api/v1/documents.py",
                      "providers": [], "note": "загрузка документов вручную"},
}


def transports_matrix() -> list[dict]:
    """Матрица транспортов ТЗ 12.7 для API/UI (R-12-004)."""
    return [{"transport": t, **meta} for t, meta in TRANSPORT_MATRIX.items()]


def format_registry() -> list[dict]:
    """Реестр форматов импорта: формат → парсер/движок/статус (R-12-004)."""
    return [{"format": name, **{k: v for k, v in meta.items() if k != "module"}}
            for name, meta in FORMAT_REGISTRY.items()]
