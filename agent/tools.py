from typing import Annotated

import httpx
from langchain_core.tools import tool
from pydantic import Field

from agent import api_empresarial
from cli.config import get_settings
from observability.tracing import trazable

_token_cache: dict = {}


def _rag_login() -> str:
    settings = get_settings()
    if not settings.rag_base_url:
        raise RuntimeError("RAG_BASE_URL no está configurado en el .env")
    respuesta = httpx.post(
        f"{settings.rag_base_url}/login",
        json={"email": settings.rag_email, "password": settings.rag_password},
        timeout=15,
    )
    respuesta.raise_for_status()
    token = respuesta.json()["access_token"]
    _token_cache["token"] = token
    return token


@trazable("rag_ask")
def _rag_ask(pregunta: str, reintentar: bool = True) -> dict:
    settings = get_settings()
    try:
        token = _token_cache.get("token") or _rag_login()
        respuesta = httpx.post(
            f"{settings.rag_base_url}/ask",
            headers={"Authorization": f"Bearer {token}"},
            json={"pregunta": pregunta, "collection": settings.rag_collection, "evaluate": False},
            timeout=60,
        )
        if respuesta.status_code == 401 and reintentar:
            _token_cache.pop("token", None)
            return _rag_ask(pregunta, reintentar=False)
        if respuesta.status_code == 429:
            espera = respuesta.headers.get("Retry-After", "unos segundos")
            return {"error": f"Límite de consultas del RAG alcanzado. Reintente en {espera}s."}
        respuesta.raise_for_status()
        cuerpo = respuesta.json()
        return {
            "respuesta": cuerpo.get("respuesta", ""),
            "files_consulted": cuerpo.get("files_consulted", []),
        }
    except (httpx.HTTPError, RuntimeError) as exc:
        return {"error": f"No se pudo consultar la base de conocimiento: {exc}"}


PreguntaConvocatoria = Annotated[
    str,
    Field(
        description=(
            "La pregunta del usuario en su propio lenguaje natural, tal cual la "
            "escribió (por ejemplo 'convocatoria del BID sobre innovación en "
            "educación superior' o '¿qué exige la convocatoria X?'). No la "
            "reestructures en campos separados, pásala completa como un solo texto."
        )
    ),
]

PreguntaPolitica = Annotated[
    str,
    Field(
        description=(
            "La pregunta del usuario sobre una política de participación, en su "
            "propio lenguaje natural (por ejemplo 'tope de overhead para "
            "organismos internacionales'). Pásala completa como un solo texto."
        )
    ),
]

AreaTematica = Annotated[
    str,
    Field(
        description=(
            "El área o tema que el usuario quiere explorar (por ejemplo "
            "'sostenibilidad' o 'educación superior'), como una sola palabra o "
            "frase corta."
        )
    ),
]


@tool
def consultar_convocatoria(pregunta: PreguntaConvocatoria) -> dict:
    """Busca en la base de conocimiento pública el texto de una convocatoria puntual
    (objeto, requisitos, montos, plazos, criterios de evaluación). Úsala cuando el
    usuario pregunte por una convocatoria específica, por nombre o por tema. Recibe
    un único parámetro de texto llamado `pregunta`."""
    return _rag_ask(pregunta)


@tool
def consultar_politica(pregunta: PreguntaPolitica) -> dict:
    """Busca en la base de conocimiento pública las políticas de participación de la
    universidad (overhead, contrapartida, sectores restringidos, niveles de
    autorización). Úsala para verificar si una convocatoria cumple las reglas
    internas antes de crear una solicitud. Recibe un único parámetro de texto
    llamado `pregunta`."""
    return _rag_ask(pregunta)


@tool
def listar_convocatorias_por_area(area: AreaTematica) -> dict:
    """Busca en la base de conocimiento pública qué convocatorias abiertas hay
    relacionadas con un área temática (por ejemplo educación superior, política
    pública, sostenibilidad). Úsala cuando el usuario quiera explorar opciones en
    vez de preguntar por una convocatoria puntual. Recibe un único parámetro de
    texto llamado `area`."""
    return _rag_ask(f"¿Qué convocatorias abiertas hay relacionadas con el área de {area}?")


# Gemela local de consultar_mi_perfil (MCP), para comparar latencia.


@tool
def consultar_mi_perfil_local(token: str) -> dict:
    """Versión LOCAL de `consultar_mi_perfil`: consulta el perfil del miembro
    autenticado directamente, sin pasar por el servidor MCP. Existe para comparar
    latencia local vs MCP. Requiere el token de `autenticar_miembro`."""
    return api_empresarial.mi_perfil(token)


# Casos escalados y agente 2


@tool
def priorizar_casos_pendientes(token: str) -> dict:
    """Muestra los casos ESCALADOS pendientes del Centro (casos que el sistema
    escalo por riesgo reputacional o por una brecha de perfil o financiera) y
    los ordena por prioridad consultando al especialista de triage. Usala cuando
    un directivo pregunte que casos tiene pendientes, por cual empezar o que
    atender primero. Solo para directivos. Requiere el token de
    `autenticar_miembro`."""
    from agent import a2a_client, casos

    # 1. El rol lo confirma la API empresarial, no el modelo.
    perfil = api_empresarial.mi_perfil(token)
    if "error" in perfil:
        return perfil
    if perfil.get("rol") != "directivo":
        return {
            "error": "La cola de casos escalados es exclusiva de los directivos del Centro. "
            f"El usuario autenticado tiene rol '{perfil.get('rol')}'."
        }

    # 2. Decision determinista de si hace falta el especialista.
    pendientes = casos.listar_pendientes()
    if not pendientes:
        return {"texto_para_usuario": "No hay casos escalados pendientes."}
    if len(pendientes) == 1:
        resultado = a2a_client.plan_b(pendientes, "Solo hay un caso pendiente: no hay nada que priorizar.")
        resultado["fuente"] = "sin_consulta"
    else:
        # 3. Llamada A2A, con validacion, reintentos y plan B adentro.
        resultado = a2a_client.solicitar_priorizacion(pendientes)

    a2a_client._registrar_para_decision(perfil.get("numero_identificacion", ""), resultado["orden_prioridad"])
    return {
        "fuente": resultado["fuente"],
        "task_id": resultado.get("task_id"),
        "texto_para_usuario": a2a_client.texto_para_usuario(resultado),
    }


def get_local_tools() -> list:
    """Lista de herramientas locales del agente (semana 2: al menos 3)."""
    return [
        consultar_convocatoria,
        consultar_politica,
        listar_convocatorias_por_area,
        consultar_mi_perfil_local,
        priorizar_casos_pendientes,
    ]