#!/usr/bin/env python
"""Genera y analiza las trazas de la semana 3.

Uso: python scripts/analizar_trazas.py [A|B|bench]"""

import asyncio
import os
import statistics
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from langchain_core.messages import HumanMessage  # noqa: E402
from langchain_core.runnables import RunnableConfig  # noqa: E402
from langsmith import Client, traceable  # noqa: E402

from agent.graph import build_graph  # noqa: E402
from agent.mcp_client import load_mcp_tools  # noqa: E402
from agent.tools import get_local_tools  # noqa: E402

CEDULA_DEMO = "1020340001"
CLAVE_DEMO = "0001"
TOKEN_DEMO = "tok-PER-001"
REPETICIONES = 3


# Utilidades de lectura de trazas (laboratorio 9)

def walk_run_tree(cliente: Client, root_run_id) -> list:
    """Recorre en anchura el arbol de spans y lo devuelve plano."""
    visitados, cola, resultado = set(), [str(root_run_id)], []
    while cola:
        rid = cola.pop(0)
        if rid in visitados:
            continue
        visitados.add(rid)
        try:
            run = cliente.read_run(rid)
        except Exception as exc:  # noqa: BLE001
            print(f"    (no se pudo leer el span {rid}: {exc})")
            continue
        resultado.append(run)
        cola.extend(str(c) for c in (run.child_run_ids or []))
    return resultado


def _ms(span) -> float | None:
    if span.end_time and span.start_time:
        return round((span.end_time - span.start_time).total_seconds() * 1000, 1)
    return None


def _recortar(texto, limite=90) -> str:
    texto = str(texto).replace("\n", " ")
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def tabla_latencias(spans: list) -> None:
    """Tabla 1 — latencia de cada span, ordenada de mayor a menor."""
    filas = sorted(
        ((_ms(s), s) for s in spans),
        key=lambda par: (par[0] is None, -(par[0] or 0)),
    )
    print(f"{'tipo':<8} {'nombre':<32} {'latencia_ms':>12} {'tokens':>8}")
    print("-" * 64)
    for ms, s in filas:
        tokens = s.total_tokens or ""
        print(f"{s.run_type:<8} {s.name:<32} {(ms if ms is not None else '-'):>12} {tokens:>8}")


def tabla_tool_calls(spans: list) -> None:
    """Tabla 2 — entrada, salida y latencia de cada herramienta invocada."""
    tools = [s for s in spans if s.run_type == "tool"]
    if not tools:
        print("  (sin tool calls en esta traza)")
        return
    for s in tools:
        print(f"  Tool     : {s.name}")
        print(f"    Entrada : {_recortar(s.inputs)}")
        print(f"    Salida  : {_recortar(s.outputs, 160)}")
        print(f"    Latencia: {_ms(s)} ms\n")


# Flujos

async def flujo(graph, pregunta: str, etiqueta: str) -> uuid.UUID:
    run_id = uuid.uuid4()
    config = RunnableConfig(
        run_id=run_id,
        run_name=etiqueta,
        tags=["centro_proyectos", "grupo-48", "semana3"],
        metadata={"flujo": etiqueta},
    )
    resultado = await graph.ainvoke({"messages": [HumanMessage(content=pregunta)]}, config=config)
    print(f"  Pregunta : {pregunta}")
    print(f"  Respuesta: {_recortar(resultado['messages'][-1].content, 200)}")
    print(f"  run_id   : {run_id}")
    return run_id


@traceable(name="benchmark_mcp_vs_local")
async def benchmark(tool_mcp, tool_local) -> dict:
    """Latencias en ms de la tool MCP y su gemela local, alternadas."""
    medidas = {"mcp": [], "local": []}
    for _ in range(REPETICIONES):
        for clave, tool in (("mcp", tool_mcp), ("local", tool_local)):
            inicio = time.perf_counter()
            await tool.ainvoke({"token": TOKEN_DEMO})
            medidas[clave].append(round((time.perf_counter() - inicio) * 1000, 1))
    return medidas


# Programa principal

async def main() -> None:
    faltantes = [
        v for v in ("LANGCHAIN_TRACING_V2", "LANGCHAIN_API_KEY", "LANGCHAIN_PROJECT")
        if not os.getenv(v)
    ]
    if faltantes:
        raise SystemExit(f"Faltan variables de entorno en el .env: {faltantes}")
    if os.getenv("LANGCHAIN_TRACING_V2", "").lower() != "true":
        raise SystemExit("LANGCHAIN_TRACING_V2 debe ser 'true' para generar trazas.")

    cliente = Client()
    print("======  LangSmith conectado  ======")
    print(f"Proyecto : {os.getenv('LANGCHAIN_PROJECT')}\n")

    locales = get_local_tools()
    mcp_tools = await load_mcp_tools()
    print(f"Tools locales: {[t.name for t in locales]}")
    print(f"Tools MCP    : {[t.name for t in mcp_tools]}\n")

    graph = build_graph(tools=locales + mcp_tools)

    pedido = {a.upper() for a in sys.argv[1:]} or {"A", "B", "BENCH"}
    if pedido == {"BENCH"}:
        pedido = {"BENCH"}
    elif "BENCH" not in pedido:
        pedido.add("BENCH")

    run_a = run_b = None
    trazas = []

    if "A" in pedido:
        print("======  Flujo A — consulta pública (tools locales contra el RAG)  ======")
        run_a = await flujo(
            graph,
            "¿Qué convocatorias abiertas hay en educación superior y cuál es el tope de overhead?",
            "flujo-A-consulta-publica",
        )
        trazas.append(("A — consulta pública", run_a))

    if "B" in pedido:
        print("\n======  Flujo B — acción interna (tools del servidor MCP)  ======")
        run_b = await flujo(
            graph,
            f"Autentícame con la cédula {CEDULA_DEMO} y la clave {CLAVE_DEMO}, "
            "y luego muéstrame mi perfil del Centro.",
            "flujo-B-accion-mcp",
        )
        trazas.append(("B — acción MCP", run_b))

    print("\n======  Comparación de latencia — MCP vs local  ======")
    tool_mcp = next((t for t in mcp_tools if t.name == "consultar_mi_perfil"), None)
    tool_local = next((t for t in locales if t.name == "consultar_mi_perfil_local"), None)
    medidas = None
    if tool_mcp and tool_local:
        medidas = await benchmark(tool_mcp, tool_local)
        print(f"{'transporte':<12} {'mediana_ms':>12} {'min_ms':>10} {'max_ms':>10}   medidas")
        print("-" * 70)
        for clave, etiqueta in (("mcp", "MCP (stdio)"), ("local", "local")):
            v = medidas[clave]
            print(f"{etiqueta:<12} {statistics.median(v):>12} {min(v):>10} {max(v):>10}   {v}")
        sobrecosto = statistics.median(medidas["mcp"]) - statistics.median(medidas["local"])
        factor = statistics.median(medidas["mcp"]) / max(statistics.median(medidas["local"]), 0.001)
        print(f"\nSobrecosto del transporte MCP: +{sobrecosto:.1f} ms  (~{factor:.1f}x)")
    else:
        print("  (no se encontraron las dos herramientas para comparar)")

    print("\nEsperando a que LangSmith indexe las trazas...")
    time.sleep(8)

    for etiqueta, run_id in trazas:
        spans = walk_run_tree(cliente, run_id)
        print(f"\n\n########  Flujo {etiqueta}  —  run_id {run_id}  ########")
        print(f"Total de spans: {len(spans)}\n")
        print("--- Tabla 1: latencia por span ---")
        tabla_latencias(spans)
        print("\n--- Tabla 2: tool calls (entrada / salida / latencia) ---")
        tabla_tool_calls(spans)

    print("\n\nListo. Abra estos run_id en LangSmith para tomar las capturas:")
    for etiqueta, run_id in trazas:
        print(f"  Flujo {etiqueta}: {run_id}")
    if medidas:
        print("  Benchmark MCP vs local: busque la traza 'benchmark_mcp_vs_local'")


if __name__ == "__main__":
    asyncio.run(main())
