"""Servidor MCP (stdio) con las acciones que exigen autenticacion."""

import sys
from pathlib import Path
from typing import Annotated

from pydantic import Field

# Corre como subproceso suelto: agrega la raiz del proyecto al path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from agent import api_empresarial  # noqa: E402

mcp = FastMCP(
    name="centro-proyectos-mcp-server",
    instructions=(
        "Servidor MCP del Centro de Proyectos y Consultoría. Expone las acciones "
        "sobre datos internos: autenticación de miembros y consulta del perfil propio."
    ),
)


@mcp.tool()
def verificar_estado_servicio() -> str:
    """Verifica que el servidor MCP del Centro de Proyectos esté en línea y operativo."""
    return "Servicio MCP del Centro de Proyectos activo y respondiendo correctamente."


@mcp.tool()
def autenticar_miembro(
    numero_identificacion: Annotated[
        str, Field(description="Número de cédula del miembro del Centro, solo dígitos.")
    ],
    clave: Annotated[str, Field(description="Clave personal de 4 dígitos.")],
) -> dict:
    """Autentica a un miembro del Centro de Proyectos con su cédula y su clave de
    4 dígitos. Devuelve un token de sesión y el ROL (personal | directivo), que
    determina qué puede hacer después. Es el PRIMER paso obligatorio antes de
    consultar cualquier dato interno del Centro."""
    return api_empresarial.autenticar(numero_identificacion, clave)


@mcp.tool()
def consultar_mi_perfil(
    token: Annotated[
        str, Field(description="Token de sesión devuelto por autenticar_miembro.")
    ],
) -> dict:
    """Consulta el perfil del miembro autenticado: sección, experticia, nivel,
    dedicación e historial. Úsala para evaluar si esa persona encaja en una
    convocatoria. Requiere haber llamado antes a autenticar_miembro."""
    return api_empresarial.mi_perfil(token)


if __name__ == "__main__":
    mcp.run(transport="stdio")
