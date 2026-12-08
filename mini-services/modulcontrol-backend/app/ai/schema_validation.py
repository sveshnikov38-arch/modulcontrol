"""Schema-валидация structured output AI (ТЗ 7.70-7.71 «Backend валидирует результат»,
11.30 «broken JSON → validate → repair/retry → validate», DoD 11.62 «output проходит
schema validation»; roadmap §C-10 кр.2).

Подмножество JSON Schema, используемое спецификациями агентов (app/ai/agents.py):
type (строка или список), properties, required, items, enum. Внешние зависимости
не вводятся (jsonschema-библиотека не подключена — контрактное подмножество
закрыто локальным валидатором, В9/В10 не затрагиваются).

Консервативное правило: проверяются ТОЛЬКО присутствующие в выводе поля,
заявленные в properties (тип/enum); отсутствующее незаявленное поле — не ошибка,
отсутствующее заявленное — ошибка только при required. Расширения вывода
агентом (поля вне properties) не запрещены — спека описывает контракт
structured output, а не запрещает дополнительные факты.

5-ступенчатый pipeline (roadmap §C-10 кр.2 «невалидный ответ → fail, не мусор»):
  1) PARSE — значение является разобранной JSON-структурой ожидаемого корневого типа;
  2) VALIDATE — структурная проверка по schema;
  3) REPAIR/RETRY — один повторный вызов источника (модели/раннера);
  4) RE-VALIDATE — повторная проверка результата retry;
  5) FAIL-CLOSED — «AI result rejected»: мусор не попадает в task.output/канал,
     причина машиночитаема (SCHEMA_ERROR / INVALID_OUTPUT).
"""
from __future__ import annotations

from typing import Any

_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


def _type_ok(value: Any, expected: Any) -> bool:
    names = [expected] if isinstance(expected, str) else list(expected or [])
    for name in names:
        if name not in _TYPES:
            continue
        if name == "object":
            if isinstance(value, dict):
                return True
        elif name == "array":
            if isinstance(value, list):
                return True
        elif name == "string":
            if isinstance(value, str):
                return True
        elif name == "number":
            # bool — подкласс int в Python; булево значение числом не считается
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return True
        elif name == "integer":
            if isinstance(value, int) and not isinstance(value, bool):
                return True
        elif name == "boolean":
            if isinstance(value, bool):
                return True
        elif name == "null":
            if value is None:
                return True
    return False


def validate_against_schema(value: Any, schema: dict | None) -> list[str]:
    """Структурная проверка по контрактному подмножеству JSON Schema.

    Возвращает список машиночитаемых ошибок (пустой список = валидно).
    schema=None — валидация не применяется (свободный вывод).
    """
    if schema is None:
        return []
    errors: list[str] = []
    expected_type = schema.get("type")
    if expected_type is not None and not _type_ok(value, expected_type):
        return [f"root: ожидается тип {expected_type}, получено {type(value).__name__}"]
    if isinstance(value, dict):
        properties = schema.get("properties") or {}
        for req in schema.get("required") or []:
            if req not in value:
                errors.append(f"{req}: обязательное поле отсутствует")
        for field, subschema in properties.items():
            if field not in value or not isinstance(subschema, dict):
                continue
            sub_value = value[field]
            sub_errors = validate_against_schema(sub_value, subschema)
            errors.extend(e.replace("root: ", f"{field}: ", 1) for e in sub_errors)
            if isinstance(sub_value, (str, int, float, bool)) and "enum" in subschema:
                if sub_value not in (subschema["enum"] or []):
                    errors.append(f"{field}: значение вне enum {subschema['enum']}")
    elif isinstance(value, list) and isinstance(schema.get("items"), dict):
        for idx, item in enumerate(value[:200]):  # ограничение на перебор
            for e in validate_against_schema(item, schema["items"]):
                errors.append(f"[{idx}].{e}" if not e.startswith("root:") else f"[{idx}] {e}")
    return errors


def is_valid(value: Any, schema: dict | None) -> bool:
    return not validate_against_schema(value, schema)


class AiSchemaRejected(Exception):
    """Ступень 5 fail-closed: результат модели не прошёл schema-валидацию после retry.

    Машиночитаемая причина; переводится оркестратором в INVALID_OUTPUT
    (classify_ai_failure) — мусор не попадает в бизнес-слой (ТЗ 7.71, 11.30).
    """
