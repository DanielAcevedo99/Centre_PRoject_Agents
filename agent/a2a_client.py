"""Cliente A2A del agente 1 hacia el agente 2.

Sanea el lote, valida la respuesta, reintenta segun la semana 7 y cae al
plan B (orden por plazo) si no se resuelve. Timeout de 45 s, no 30 s."""

import re
import uuid
from datetime import date

import httpx

from cli.config import get_settings
from observability.tracing import trazable

ESTADOS_VALIDOS = {"completed", "failed", "input_required"}
MAX_MOTIVO = 300
_MARCADOR = re.compile(r"\[[A-ZÁÉÍÓÚÑ0-9 _\-]{2,}\]")

# Ultimo lote priorizado para el HITL. Nunca entra al contexto del modelo.
_ultima_priorizacion: dict | None = None


def tomar_priorizacion_pendiente() -> dict | None:
    """El CLI la consume una sola vez despues del turno en que se priorizo."""
    global _ultima_priorizacion
    dato, _ultima_priorizacion = _ultima_priorizacion, None
    return dato


def _registrar_para_decision(cedula: str, casos: list[dict]) -> None:
    global _ultima_priorizacion
    _ultima_priorizacion = {"cedula": cedula, "casos": {c["caso_id"]: c for c in casos}}


# Saneamiento y validacion


def sanear_motivo(texto: str) -> str:
    limpio = texto.replace("\r", " ").replace("\n", " ")
    limpio = _MARCADOR.sub(" ", limpio)
    limpio = re.sub(r"\s+", " ", limpio).strip()
    return limpio[:MAX_MOTIVO]


def armar_lote(pendientes: list[dict], task_id: str) -> dict:
    """Lote que viaja al agente 2. `escalado_por` (una cedula) se queda aqui."""
    return {
        "task_id": task_id,
        "rol_solicitante": "directivo",
        "fecha_referencia": date.today().isoformat(),
        "casos": [
            {
                "caso_id": c["caso_id"],
                "tipo": c["tipo"],
                "convocatoria_id": c["convocatoria_id"],
                "plazo": c["plazo"],
                "motivo": sanear_motivo(c["motivo"]),
            }
            for c in pendientes
        ],
    }


def validar_respuesta(resp: dict, task_id: str, ids_enviados: set[str]) -> str | None:
    """Reglas de la semana 7 (3.2). Devuelve el motivo del rechazo o None."""
    if not isinstance(resp, dict):
        return "la respuesta no es un objeto JSON"
    if resp.get("task_id") != task_id:
        return f"task_id distinto al enviado ({resp.get('task_id')})"
    if resp.get("estado") not in ESTADOS_VALIDOS:
        return f"estado desconocido: {resp.get('estado')}"
    if resp["estado"] != "completed":
        return None  # failed / input_required son respuestas validas
    orden = resp.get("orden_prioridad")
    if not isinstance(orden, list) or not orden:
        return "orden_prioridad vacio en una respuesta completed"
    ids = [o.get("caso_id") for o in orden]
    if set(ids) != ids_enviados or len(ids) != len(ids_enviados):
        sobran = set(ids) - ids_enviados
        faltan = ids_enviados - set(ids)
        return f"caso_id no coinciden con el lote (sobran {sorted(sobran)}, faltan {sorted(faltan)})"
    scores = []
    for o in orden:
        try:
            score, ajuste = float(o["score"]), float(o["ajuste"])
        except (KeyError, TypeError, ValueError):
            return f"score o ajuste invalido en {o.get('caso_id')}"
        if not 0.0 <= score <= 10.0:  # con los pesos vigentes el maximo es 8.0 + 2.0
            return f"score fuera de rango en {o['caso_id']}: {score}"
        if abs(ajuste) > 2.0:
            return f"ajuste supera el tope de 2.0 en {o['caso_id']}: {ajuste}"
        if not o.get("justificacion"):
            return f"falta la justificacion de {o['caso_id']}"
        scores.append(score)
    if scores != sorted(scores, reverse=True):
        return "el orden recibido no coincide con los scores de mayor a menor"
    return None


# Plan B


def plan_b(pendientes: list[dict], razon: str, motivo_rechazo: str | None = None) -> dict:
    """Orden solo por plazo, sin scores ni justificaciones inventadas."""
    orden = sorted(pendientes, key=lambda c: (c["plazo"], c["caso_id"]))
    return {
        "fuente": "plan_b",
        "aviso": razon,
        "motivo_rechazo": motivo_rechazo,
        "orden_prioridad": [
            {"caso_id": c["caso_id"], "tipo": c["tipo"], "convocatoria_id": c["convocatoria_id"], "plazo": c["plazo"]}
            for c in orden
        ],
        "resumen": None,
    }


# Llamada al agente 2


def _encabezados_de_traza() -> dict:
    """Encabezados de LangSmith para la traza distribuida."""
    try:
        from langsmith.run_helpers import get_current_run_tree

        rt = get_current_run_tree()
        return rt.to_headers() if rt else {}
    except Exception:  # noqa: BLE001 — el tracing nunca debe romper la llamada
        return {}


@trazable("a2a_agente2")
def _enviar(lote: dict, nudge: bool = False) -> httpx.Response:
    s = get_settings()
    cuerpo = dict(lote)
    if nudge:
        # Reintento con el formato esperado explicito: repetir igual no sirve.
        cuerpo["formato_esperado"] = (
            "task_id identico; estado en completed|failed|input_required; "
            "orden_prioridad con caso_id, score_base, ajuste, score y justificacion"
        )
    return httpx.post(
        f"{s.agente2_url.rstrip('/')}/tasks",
        json=cuerpo,
        headers=_encabezados_de_traza(),
        timeout=httpx.Timeout(s.agente2_timeout, connect=5.0),
    )


def solicitar_priorizacion(pendientes: list[dict]) -> dict:
    """Envia el lote y devuelve un resultado validado o el plan B. No lanza."""
    task_id = str(uuid.uuid4())
    lote = armar_lote(pendientes, task_id)
    ids = {c["caso_id"] for c in pendientes}

    intentos_conexion = 0
    intentos_formato = 0
    nudge = False
    while True:
        try:
            r = _enviar(lote, nudge=nudge)
        except httpx.TimeoutException:
            # Una demora indica carga: reintentar la empeora. Directo a plan B.
            return plan_b(
                pendientes,
                f"El especialista tardo mas de {get_settings().agente2_timeout:.0f} s. "
                "Puede volver a pedir la priorizacion en unos minutos.",
            ) | {"task_id": task_id}
        except httpx.HTTPError:
            if intentos_conexion == 0:
                intentos_conexion += 1
                continue  # 1 reintento con el mismo task_id (idempotente)
            return plan_b(
                pendientes, "La priorizacion del especialista no esta disponible en este momento."
            ) | {"task_id": task_id}

        try:
            resp = r.json()
        except ValueError:
            resp = None
        error = validar_respuesta(resp, task_id, ids)
        if error:
            if intentos_formato == 0:
                intentos_formato += 1
                nudge = True
                continue
            # El detalle queda en la traza, no se le muestra al usuario.
            return plan_b(pendientes, "No se pudo priorizar: la respuesta del especialista no fue valida.") | {
                "task_id": task_id,
                "_error_validacion": error,
            }

        if resp["estado"] != "completed":
            return plan_b(
                pendientes,
                "El especialista no pudo resolver la priorizacion.",
                motivo_rechazo=resp.get("motivo_rechazo"),
            ) | {"task_id": task_id}

        por_id = {c["caso_id"]: c for c in pendientes}
        return {
            "fuente": "especialista",
            "task_id": task_id,
            "validado": bool(resp.get("validado", False)),
            "aviso": None if resp.get("validado") else (
                "El orden y los scores son correctos, pero el resumen no paso la revision "
                "del especialista: " + (resp.get("motivo_rechazo") or "")
            ),
            "motivo_rechazo": resp.get("motivo_rechazo"),
            "orden_prioridad": [
                o | {
                    "tipo": por_id[o["caso_id"]]["tipo"],
                    "convocatoria_id": por_id[o["caso_id"]]["convocatoria_id"],
                    "plazo": por_id[o["caso_id"]]["plazo"],
                }
                for o in resp["orden_prioridad"]
            ],
            "resumen": resp.get("resumen"),
        }


def texto_para_usuario(resultado: dict) -> str:
    """Salida determinista para el usuario: ningun numero pasa por el LLM."""
    lineas = []
    if resultado["fuente"] == "especialista":
        lineas.append("Priorizacion del especialista de triage:")
        for i, o in enumerate(resultado["orden_prioridad"], 1):
            lineas.append(
                f"{i}. {o['caso_id']} ({o['tipo']}, {o['convocatoria_id']}, vence {o['plazo']}) "
                f"score {o['score']} = base {o['score_base']} + ajuste {o['ajuste']}. {o['justificacion']}"
            )
        if resultado.get("resumen"):
            lineas.append(f"Resumen: {resultado['resumen']}")
    else:
        lineas.append("Casos pendientes ordenados SOLO por plazo (sin priorizacion del especialista):")
        for i, o in enumerate(resultado["orden_prioridad"], 1):
            lineas.append(f"{i}. {o['caso_id']} ({o['tipo']}, {o['convocatoria_id']}), vence {o['plazo']}")
        if resultado.get("motivo_rechazo"):
            lineas.append(f"Razon del especialista: {resultado['motivo_rechazo']}")
    if resultado.get("aviso"):
        lineas.append(f"Aviso: {resultado['aviso']}")
    return "\n".join(lineas)
