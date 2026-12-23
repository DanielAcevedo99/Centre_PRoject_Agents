

import os
import sys
from pathlib import Path
from langchain_mcp_adapters.client import MultiServerMCPClient

# Ruta absoluta al script del servidor MCP
SERVER_PATH = Path(__file__).resolve().parent.parent / "mcp_server" / "server.py"

async def load_mcp_tools() -> list:
    """Descubre y devuelve las herramientas expuestas por su servidor MCP."""
    client = MultiServerMCPClient(
        {
            "centro-proyectos": {
                "command": sys.executable,
                "args": [str(SERVER_PATH)],
                "transport": "stdio",
                # El SDK de MCP no propaga el entorno: sin esto falla API_BASE_URL en Docker.
                "env": dict(os.environ),
            }
        }
    )
    return await client.get_tools()


async def load_mcp_tools_safe() -> tuple[list, str | None]:
    """Variante tolerante para el CLI: retorna (tools, error)."""
    try:
        return await load_mcp_tools(), None
    except Exception as exc:  # noqa: BLE001
        return [], str(exc)