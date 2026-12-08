"""Agent Graph: декларативный граф агентов с ветвлением, схождением и параллелизмом
(W14 Block D; ТЗ 7.39, 11.8-11.10).

В отличие от AGENT_CHAINS (строгая последовательность), граф описывает узлы с
зависимостями (depends_on). Исполнение — уровнями топологического порядка
(алгоритм Кана): узлы уровня не зависят друг от друга и запускаются ПАРАЛЛЕЛЬНО
(asyncio.gather, каждому узлу — своя сессия БД; SQLite-записи сериализуются
движком, читатели не блокируют друг друга в WAL-режиме). Вывод каждого узла
передаётся зависимым узлам через контекст (graph:{node}:output), но не подменяет
их собственные данные — Evidence Engine («не генерировать — доказывать»).

Final Analysis (ТЗ 7.39): после схождения граф формирует сводку из выводов узлов.

Политика отказа: узел FAILED → зависимые узлы помечаются SKIPPED, граф
завершается с honest-статусом (completed=false, failed_node) — деградация
не маскируется.
"""
from __future__ import annotations

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# Декларативные графы (ТЗ 7.39). levels вычисляются из depends_on автоматически.
AGENT_GRAPHS: dict[str, dict] = {
    "PROJECT_HEALTH_GRAPH": {
        "name": "Граф здоровья проекта (ветвление → слияние)",
        "description": "Ветка A: аудит проекта; ветка B: риски; ветка C: прогноз. "
                       "Слияние: Final Analysis поверх трёх выводов (всегда FORECAST-пометка для прогнозной части).",
        "entity_type": "project",
        "nodes": [
            {"code": "audit", "agent": "PROJECT_AUDITOR", "depends_on": []},
            {"code": "risks", "agent": "RISK_ANALYST", "depends_on": []},
            {"code": "forecast", "agent": "FORECAST_AGENT", "depends_on": []},
            {"code": "final", "agent": "REPORTING_AGENT", "depends_on": ["audit", "risks", "forecast"]},
        ],
    },
    "PROCUREMENT_REVIEW_GRAPH": {
        "name": "Граф проверки закупок",
        "description": "Ветка A: аномалии закупок; ветка B: supplier intelligence. Слияние: сводка.",
        "entity_type": "project",
        "nodes": [
            {"code": "procurement", "agent": "PROCUREMENT_ANALYST", "depends_on": []},
            {"code": "execution", "agent": "EXECUTION_ANALYST", "depends_on": []},
            {"code": "final", "agent": "REPORTING_AGENT", "depends_on": ["procurement", "execution"]},
        ],
    },
}


def graph_levels(nodes: list[dict]) -> list[list[dict]]:
    """Топологические уровни (алгоритм Кана). Цикл → ValueError (граф невалиден)."""
    remaining = {n["code"]: n for n in nodes}
    done: set[str] = set()
    levels: list[list[dict]] = []
    while remaining:
        ready = [n for n in remaining.values()
                 if all(dep in done for dep in n.get("depends_on", []))]
        if not ready:
            raise ValueError("Граф агентов содержит цикл зависимостей")
        levels.append([remaining.pop(n["code"]) for n in ready])
        done.update(n["code"] for n in ready)
    return levels


async def _run_node(node: dict, *, organization_id: str, entity_type: str | None,
                    entity_id: str | None, requested_by: str | None, context: dict) -> dict:
    """Один узел графа — отдельная сессия БД (параллельные узлы не делят сессию)."""
    from app.core.db import SessionLocal
    from app.ai.agents import AGENTS, run_agent

    spec = AGENTS[node["agent"]]
    async with SessionLocal() as node_session:
        task = await run_agent(
            node_session, organization_id=organization_id, agent_code=node["agent"],
            task_type=(spec.task_types or ["GRAPH"])[0], entity_type=entity_type,
            entity_id=entity_id, requested_by=requested_by, context=context)
        await node_session.commit()
    return {"node": node["code"], "agent": node["agent"], "task_id": task.id,
            "status": task.status, "output": task.output or {}, "error": task.error}


async def run_graph(session: AsyncSession, *, organization_id: str, graph_code: str,
                    entity_id: str | None, requested_by: str | None,
                    context: dict | None = None) -> dict:
    """Параллельный прогон графа агентов (ТЗ 7.39, 11.10: ветвление/схождение).

    Уровни исполняются последовательно, узлы внутри уровня — параллельно
    (asyncio.gather с раздельными сессиями). Выводы узлов попадают в контекст
    зависимых узлов (graph:{node}:output) и в Final Analysis.
    """
    graph = AGENT_GRAPHS.get(graph_code)
    if not graph:
        raise ValueError(f"Неизвестный граф: {graph_code}")
    entity_type = graph.get("entity_type")
    graph_context: dict = dict(context or {})
    node_results: dict[str, dict] = {}
    skipped: list[str] = []
    failed_node: str | None = None
    parallel_groups = 0

    for level in graph_levels(graph["nodes"]):
        if failed_node:
            skipped.extend(n["code"] for n in level)
            continue
        # Выводы завершённых узлов — контекст зависимых (подсказка, не подмена данных)
        node_context = dict(graph_context)
        for code, res in node_results.items():
            node_context[f"graph:{code}:output"] = {
                k: v for k, v in (res.get("output") or {}).items()
                if isinstance(v, (str, int, float, bool))}
        if len(level) > 1:
            parallel_groups += 1
        results = await asyncio.gather(*[
            _run_node(n, organization_id=organization_id, entity_type=entity_type,
                      entity_id=entity_id, requested_by=requested_by, context=node_context)
            for n in level], return_exceptions=True)
        for node, res in zip(level, results):
            if isinstance(res, Exception):
                node_results[node["code"]] = {"node": node["code"], "agent": node["agent"],
                                              "status": "FAILED", "output": {}, "error": str(res)}
            else:
                node_results[node["code"]] = res
            if node_results[node["code"]]["status"] != "COMPLETED":
                failed_node = node["code"]

    # Final Analysis: детерминированная сводка поверх выводов узлов (ТЗ 7.39)
    final_summary = {
        "nodes_completed": sum(1 for r in node_results.values() if r["status"] == "COMPLETED"),
        "nodes_total": len(graph["nodes"]),
        "failed_node": failed_node,
        "outputs": {code: {k: v for k, v in (r.get("output") or {}).items()
                           if isinstance(v, (str, int, float, bool))}
                    for code, r in node_results.items()},
    }
    return {
        "graph": graph_code, "name": graph["name"], "entity_id": entity_id,
        "nodes": [node_results[n["code"]] for n in graph["nodes"] if n["code"] in node_results]
                 + [{"node": c, "status": "SKIPPED"} for c in skipped],
        "parallel_groups": parallel_groups,
        "skipped": skipped, "completed": failed_node is None and not skipped,
        "final_analysis": final_summary,
    }


def graph_registry() -> list[dict]:
    """Реестр графов для API (с именами агентов и вычисленными уровнями)."""
    from app.ai.agents import AGENTS

    out = []
    for code, g in AGENT_GRAPHS.items():
        try:
            levels = [[n["code"] for n in level] for level in graph_levels(g["nodes"])]
        except ValueError:
            levels = []
        out.append({"code": code, "name": g["name"], "description": g["description"],
                    "entity_type": g.get("entity_type"),
                    "nodes": [{"code": n["code"], "agent": n["agent"],
                               "name": AGENTS[n["agent"]].name if n["agent"] in AGENTS else n["agent"],
                               "depends_on": n.get("depends_on", [])} for n in g["nodes"]],
                    "levels": levels})
    return out
