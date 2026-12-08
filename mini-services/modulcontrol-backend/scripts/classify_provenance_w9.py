"""W9 W2: классификация provenance всех document_versions по Addendum R2 §2.2.

Dry-run по умолчанию: печатает предложение классификации, НЕ пишет БД.
--apply: выполняет классификацию через provenance.record_transition()
(единственная точка записи; append-only аудит PROVENANCE_TRANSITION).

Назначение: разовая сверка восстановленного контура (PHASE 0B, 2026-11-02):
  - 221 обычных версий → ORIGINAL + VERIFIED (verified_source=RECONCILIATION)
    при доказуемом канале регистрации (documents.source ∈ UPLOAD|EMAIL|IMPORT|API|INTEGRATION)
    и совпадении фактического SHA/размера; иначе честный UNKNOWN (VERIFIED);
  - 6 seed-заглушек → SYNTHETIC_DEMO + FILE_CORRUPTED (физическая 638-байтная
    заглушка присутствует; SHA заглушки — forensic-свидетельство в basis,
    НЕ в verified_sha256; sha256 в БД (хеш имени файла) НЕ исправляется);
  - отсутствующие файлы → FILE_MISSING; несовпадение → FILE_CORRUPTED.

БЕЗОПАСНОСТЬ: запускать ТОЛЬКО на изолированной копии БД (W1/W2 контур).
Каноническая БД этим скриптом не трогается никогда; W8-remediation — отдельное
решение владельца (R2 §2.2/§4.3), здесь не выполняется.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

_CANONICAL_DB_MARKER = "data/modulcontrol.db"


def _require_isolated_db(database_url: str) -> None:
    """Гард: скрипт обязан работать на изолированной копии БД (W1/W2 контур).

    Каноническая БД (data/modulcontrol.db) защищена от случайной записи:
    --apply на каноническом пути — SystemExit до любых операций.
    """
    normalized = database_url.replace("\\", "/")
    if _CANONICAL_DB_MARKER in normalized and "data-w12" not in normalized:
        raise SystemExit(
            "ОТКАЗ: указана каноническая БД. W2-классификация выполняется "
            "ТОЛЬКО на изолированной копии (data-w12/...). W8-remediation "
            "канонических данных — отдельное решение владельца (R2 §4.3).")


async def run(*, database_url: str, apply: bool) -> dict:
    os.environ["MODULCONTROL_DATABASE_URL"] = database_url
    # изоляция от канонического storage: классификация читает файлы контура,
    # заданного MODULCONTROL_STORAGE_DIR (для изолированной БД — изолированный storage)
    from app.core.config import settings  # noqa: E402 — после установки env
    from app.core.db import SessionLocal  # noqa: E402
    from sqlalchemy import select  # noqa: E402

    from app.models.documents import Document, DocumentVersion  # noqa: E402
    from app.services import provenance as prov  # noqa: E402
    from app.services.storage import (  # noqa: E402
        StorageFileNotFound, StorageIntegrityError, read_verified_sync,
    )
    from app.services.provenance import PhysicalCheck  # noqa: E402

    report: dict = {"apply": apply, "storage_dir": str(settings.storage_dir),
                    "entries": [], "errors": [], "counts": {}}
    async with SessionLocal() as session:
        rows = (await session.execute(
            select(DocumentVersion)
            .join(Document, Document.id == DocumentVersion.document_id)
            .order_by(DocumentVersion.storage_key))).scalars().all()
        docs = {d.id: d for d in (await session.execute(
            select(Document))).scalars().all()}
        for version in rows:
            document = docs.get(version.document_id)
            # физическая сверка БЕЗ side effects (read-only путь, без mkdir)
            try:
                data = read_verified_sync(version.storage_key, version.sha256, version.file_size)
                physical = PhysicalCheck(present=True, actual_sha256=None, actual_size=len(data))
                # classify нужно знать только факт совпадения — PhysicalCheck с фактическим sha:
                import hashlib
                physical.actual_sha256 = hashlib.sha256(data).hexdigest()
            except StorageFileNotFound:
                physical = PhysicalCheck(present=False, note="файл отсутствует")
            except (StorageIntegrityError, OSError) as exc:
                # байты есть, но не совпали (или IO) — классифицируем по факту
                import hashlib
                from app.services.storage import _resolve_read_path
                p = _resolve_read_path(version.storage_key)
                if p.exists():
                    actual = hashlib.sha256(p.read_bytes()).hexdigest()
                    physical = PhysicalCheck(present=True, actual_sha256=actual,
                                             actual_size=p.stat().st_size,
                                             note=f"integrity mismatch: {type(exc).__name__}")
                else:
                    physical = PhysicalCheck(present=False, note=f"read failed: {type(exc).__name__}")
            proposal = prov.classify_version_provenance(version, document, physical)
            entry = {
                "version_id": version.id, "storage_key": version.storage_key,
                "document_source": (document.source if document else None),
                "current": {"provenance": version.provenance, "file_state": version.file_state},
                "proposal": proposal,
            }
            if apply:
                try:
                    result = await prov.record_transition(
                        session, version=version,
                        new_provenance=proposal["provenance"],
                        new_file_state=proposal["file_state"],
                        basis_kind=proposal["basis_kind"],
                        basis_summary=proposal["basis_summary"],
                        evidence_refs=proposal["evidence_refs"],
                        actor_type="SYSTEM",
                        verified_sha256=proposal["verified_sha256"] or None,
                        verified_source=proposal["verified_source"],
                        verified_at=proposal["verified_at"],
                        provenance_basis=proposal["provenance_basis"],
                        source="SCRIPT")
                    entry["result"] = {"transitioned": result["transitioned"],
                                       "effective_classification": result["effective_classification"]}
                except prov.ProvenanceConcurrentModification as exc:
                    entry["result"] = {"error": "CONCURRENT_MODIFICATION", "detail": str(exc)}
                    report["errors"].append(entry["version_id"])
            report["entries"].append(entry)
        if apply:
            await session.commit()
        # итоговая сводка — по ВСЕМ обработанным версиям (per-org)
        from collections import Counter

        from app.services.provenance import effective_classification  # noqa: E402

        eff = Counter()
        per_org: dict[str, Counter] = {}
        for version in rows:
            label = effective_classification(version.provenance, version.file_state)
            eff[label] += 1
            per_org.setdefault(version.organization_id, Counter())[label] += 1
        report["counts"] = {
            "total_versions": len(rows),
            "by_effective_classification": dict(sorted(eff.items())),
            "by_organization": {k: dict(sorted(v.items())) for k, v in sorted(per_org.items())},
        }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="Выполнить классификацию (по умолчанию dry-run)")
    parser.add_argument("--database-url", required=True,
                        help="URL изолированной БД (sqlite+aiosqlite:///...)")
    parser.add_argument("--storage-dir", default=None,
                        help="Каталог storage изолированного контура (MC_STORAGE_DIR)")
    parser.add_argument("--output", default=None, help="Путь для JSON-отчёта")
    args = parser.parse_args()
    _require_isolated_db(args.database_url)
    if args.storage_dir:
        os.environ["MODULCONTROL_STORAGE_DIR"] = args.storage_dir
    report = asyncio.run(run(database_url=args.database_url, apply=args.apply))
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.output:
        Path(args.output).write_text(text)
    counts = report.get("counts", {})
    print(json.dumps({
        "apply": args.apply,
        "total_versions": counts.get("total_versions"),
        "by_effective_classification": counts.get("by_effective_classification"),
        "errors": len(report["errors"]),
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
