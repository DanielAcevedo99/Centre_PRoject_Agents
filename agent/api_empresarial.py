"""Unico acceso HTTP a la API empresarial.

Lo usan el servidor MCP y la tool local gemela, asi la diferencia de latencia
entre ambas es solo el transporte."""

import httpx

from cli.config import get_settings

_TIMEOUT = 15


def _base_url() -> str:
    return get_settings().api_base_url.rstrip("/") + "/centro-proyectos"


def _bearer(token: str) -> dict:
    """Acepta el token con o sin el prefijo 'Bearer'."""
    limpio = token.strip()
    if limpio.lower().startswith("bearer "):
        limpio = limpio[7:].strip()
    return {"Authorization": f"Bearer {limpio}"}


def autenticar(numero_identificacion: str, clave: str) -> dict:
    """POST /centro-proyectos/auth/login — cédula + clave de 4 dígitos."""
    try:
        respuesta = httpx.post(
            f"{_base_url()}/auth/login",
            json={"numero_identificacion": numero_identificacion, "clave": clave},
            timeout=_TIMEOUT,
        )
        if respuesta.status_code == 401:
            return {"error": "Credenciales inválidas: la cédula o la clave no coinciden."}
        respuesta.raise_for_status()
        return respuesta.json()
    except httpx.HTTPError as exc:
        return {"error": f"No se pudo contactar la API empresarial: {exc}"}


def mi_perfil(token: str) -> dict:
    """GET /centro-proyectos/personal/me — perfil de la persona autenticada."""
    try:
        respuesta = httpx.get(
            f"{_base_url()}/personal/me", headers=_bearer(token), timeout=_TIMEOUT
        )
        if respuesta.status_code == 401:
            return {"error": "Sesión no válida o expirada: vuelva a autenticarse."}
        respuesta.raise_for_status()
        return respuesta.json()
    except httpx.HTTPError as exc:
        return {"error": f"No se pudo contactar la API empresarial: {exc}"}
