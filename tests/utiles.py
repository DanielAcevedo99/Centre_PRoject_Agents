"""Utilidades de las pruebas del curso. Ninguna invoca el LLM ni la API."""

import ast
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

# Carpetas que nunca contienen código del equipo.
_IGNORADAS = {
    ".git", ".venv", "venv", "__pycache__", ".pytest_cache", "tests",
    "notebooks", "node_modules", ".langgraph_api", "build", "dist",
}


def archivos_del_proyecto():
    """Todos los .py escritos por el equipo (excluye entornos y pruebas)."""
    for ruta in RAIZ.rglob("*.py"):
        if any(parte in _IGNORADAS or parte.endswith(".egg-info") for parte in ruta.parts):
            continue
        yield ruta


def _arboles():
    for ruta in archivos_del_proyecto():
        try:
            yield ruta, ast.parse(ruta.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue  # un archivo roto no es asunto de esta prueba


def nombres_de_decoradores():
    """Decoradores aplicados a funciones del proyecto (via AST)."""
    encontrados = set()
    for _, arbol in _arboles():
        for nodo in ast.walk(arbol):
            if not isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for deco in nodo.decorator_list:
                objetivo = deco.func if isinstance(deco, ast.Call) else deco
                if isinstance(objetivo, ast.Name):
                    encontrados.add(objetivo.id)
                elif isinstance(objetivo, ast.Attribute):
                    encontrados.add(objetivo.attr)
    return encontrados


def identificadores_del_proyecto():
    """Identificadores usados en el codigo, sin comentarios ni docstrings."""
    encontrados = set()
    for _, arbol in _arboles():
        for nodo in ast.walk(arbol):
            if isinstance(nodo, ast.Name):
                encontrados.add(nodo.id)
            elif isinstance(nodo, ast.arg):
                encontrados.add(nodo.arg)
            elif isinstance(nodo, ast.Attribute):
                encontrados.add(nodo.attr)
            elif isinstance(nodo, ast.keyword) and nodo.arg:
                encontrados.add(nodo.arg)
    return encontrados


def nombres_de_nodos(grafo_compilado):
    """Nombres de los nodos de un grafo de LangGraph ya compilado, en minúscula."""
    return {str(n).lower() for n in grafo_compilado.get_graph().nodes}


def invocar(grafo, entrada, config):
    """Invoca un grafo con checkpointer sync o async."""
    try:
        return grafo.invoke(entrada, config)
    except NotImplementedError:
        import asyncio

        return asyncio.run(grafo.ainvoke(entrada, config))


def estado_de(grafo, config):
    """Lee el estado persistido de un thread, en sync o en async."""
    try:
        return grafo.get_state(config)
    except NotImplementedError:
        import asyncio

        return asyncio.run(grafo.aget_state(config))
