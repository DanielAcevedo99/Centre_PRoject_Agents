"""Contrato con el pipeline del curso. No cambiar nombres ni firmas."""


# Semana 1
def get_cli():
    """Objeto CLI del proyecto (el grupo `click`/`typer` raíz, sin invocar)."""
    from cli.main import cli

    return cli


def get_settings():
    """Configuracion con ollama_model, api_base_url y caso_negocio."""
    from cli.config import get_settings as _impl

    return _impl()


# Semana 2
def get_tools():
    """Herramientas locales, cada una con name y description."""
    from agent.tools import get_local_tools

    return get_local_tools()


def build_agent_graph(checkpointer=None):
    """Grafo principal compilado; usa el checkpointer si se recibe."""
    from agent.graph import build_graph

    return build_graph(checkpointer=checkpointer)


async def get_mcp_tools():
    """Herramientas del servidor MCP."""
    from agent.mcp_client import load_mcp_tools

    return await load_mcp_tools()


# Semana 4
def build_checkpointer():
    """Checkpointer sincrono, abierto y persistente en disco."""
    from agent.memory.checkpointer import build_checkpointer as _impl

    return _impl()


def build_store():
    """Store de memoria de largo plazo (persiste ENTRE conversaciones)."""
    from agent.memory.store import build_store as _impl

    return _impl()


# Semana 5
def build_reasoning_graph():
    """Grafo de descomposicion de tareas con max_steps."""
    from agent.reasoning.react import build_reasoning_graph as _impl

    return _impl()
