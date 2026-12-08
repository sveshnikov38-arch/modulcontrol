"""Утилиты: пагинация, сортировка по whitelist, idempotency (ТЗ 5.48-5.51, 8.9)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from fastapi import Query


@dataclass
class Page:
    page: int = 1
    page_size: int = 25

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


def page_params(page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100)) -> Page:
    """Пагинация всех списков; максимум 100 записей на страницу (ТЗ 5.49)."""
    return Page(page=page, page_size=page_size)


def apply_sort(query, model, sort: str | None, allowed_fields: dict[str, str], default: str = "-created_at"):
    """Сортировка: `?sort=-created_at`. Поле обязательно в whitelist (ТЗ 5.51)."""
    field_name = (sort or default).lstrip("-")
    column = allowed_fields.get(field_name)
    if column is None:
        field_name = default.lstrip("-")
        column = allowed_fields[field_name]
    desc = (sort or default).startswith("-")
    return query.order_by(column.desc() if desc else column.asc())


def idempotency_fingerprint(payload: dict | list | None, key: str | None) -> str:
    """Отпечаток для Idempotency-Key: повторный запрос не создаёт дубль (ТЗ 5.48, 10.64)."""
    material = json.dumps({"key": key, "payload": payload}, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(material.encode()).hexdigest()
