"""Servicio A2A del agente 2: GET /.well-known/agent.json, GET /health, POST /tasks."""

import logging
import sqlite3
import sys
import uuid
from datetime import date
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agente2.config import get_settings
from agente2.graph.grafo import build_reflexion_graph
from agente2.graph.puntuar import DB_PATH, _pesos_vigentes

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stdout,
    format="%(asctime)s [agente2] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("agente2")

TIPOS_VALIDOS = ("brecha_perfil", "brecha_financiera", "riesgo_reputacional")
MAX_CASOS = 20
MAX_MOTIVO = 300

# Datos de identidad que no deben viajar: se descartan y se anotan.
CAMPOS_IDENTIDAD = {
    "cedula", "clave", "token", "nombre", "nombre_miembro", "email",
    "escalado_por", "autorizacion", "authorization", "password",
}


class CasoIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    caso_id: str = Field(pattern=r"^ESC-\d{3}$")
    # Si faltan: input_required. Si son invalidos: failed.
    tipo: Literal["brecha_perfil", "brecha_financiera", "riesgo_reputacional"] | None = None
    convocatoria_id: str = Field(pattern=r"^CONV-\d{3}$")
    plazo: date | None = None
    motivo: str = Field(min_length=1, max_length=MAX_MOTIVO)

    @field_validator("motivo")
    @classmethod
    def sin_saltos_de_linea(cls, v: str) -> str:
        # Si llegan, el emisor no saneo el motivo: se rechaza.
        if "\n" in v or "\r" in v:
            raise ValueError("el motivo trae saltos de linea; debe llegar saneado por el agente 1")
        return v


class TareaIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    task_id: uuid.UUID
    rol_solicitante: Literal["directivo"]
    fecha_referencia: date
    casos: list[CasoIn] = Field(min_length=1, max_length=MAX_CASOS)

    @model_validator(mode="after")
    def caso_ids_unicos(self) -> "TareaIn":
        ids = [c.caso_id for c in self.casos]
        repetidos = sorted({i for i in ids if ids.count(i) > 1})
        if repetidos:
            raise ValueError(f"caso_id repetidos en el lote: {', '.join(repetidos)}")
        return self


def _respuesta(task_id, estado: str, http: int = 200, **extra) -> JSONResponse:
    cuerpo = {
        "task_id": str(task_id) if task_id else None,
        "estado": estado,
        "validado": extra.pop("validado", False),
        "orden_prioridad": extra.pop("orden_prioridad", []),
        "resumen": extra.pop("resumen", None),
        "motivo_rechazo": extra.pop("motivo_rechazo", None),
    }
    # charset explicito para que PowerShell 5 no rompa las tildes.
    return JSONResponse(status_code=http, content=cuerpo, media_type="application/json; charset=utf-8")


def _quitar_identidad(crudo: dict) -> list[str]:
    """Quita en sitio los campos de identidad y devuelve cuales descarto."""
    descartados = []
    for k in list(crudo):
        if k.lower() in CAMPOS_IDENTIDAD:
            crudo.pop(k)
            descartados.append(k)
    for i, caso in enumerate(crudo.get("casos") or []):
        if isinstance(caso, dict):
            for k in list(caso):
                if k.lower() in CAMPOS_IDENTIDAD:
                    caso.pop(k)
                    descartados.append(f"casos[{i}].{k}")
    return descartados


def _explicar_error(exc: RequestValidationError) -> str:
    partes = []
    for e in exc.errors()[:5]:
        ubicacion = ".".join(str(x) for x in e["loc"] if x != "body")
        partes.append(f"{ubicacion}: {e['msg']}")
    return "Lote rechazado por validacion. " + "; ".join(partes)


app = FastAPI(title="Agente 2 - Triage de Casos Escalados", version="1.0")
grafo = build_reflexion_graph()


@app.exception_handler(RequestValidationError)
async def validacion_fallida(request: Request, exc: RequestValidationError):
    """Errores de esquema: estado failed, sin tocar fuentes ni LLM."""
    task_id = None
    try:
        task_id = (await request.json()).get("task_id")
    except Exception:
        pass
    motivo = _explicar_error(exc)
    log.warning("task %s | failed (validacion) | %s", task_id, motivo)
    return _respuesta(task_id, "failed", http=400, motivo_rechazo=motivo)


@app.get("/.well-known/agent.json")
def agent_card():
    return {
        "name": "agente2-triage",
        "description": (
            "Especialista en triage de casos escalados del Centro de Proyectos. "
            "Ordena un lote de casos por prioridad con una formula determinista "
            "sobre su propia matriz de criterios y su historico, y redacta un "
            "resumen revisado con un ciclo de Reflexion."
        ),
        "url": "http://agente2:8001",
        "version": "1.0",
        "capabilities": {"streaming": False, "pushNotifications": False},
        "skills": [
            {
                "id": "triage_casos_escalados",
                "name": "Priorizar casos escalados",
                "description": "Recibe entre 1 y 20 casos y devuelve orden_prioridad, justificaciones y resumen.",
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
            }
        ],
    }


@app.get("/health")
def health():
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        try:
            criterios = conn.execute("SELECT COUNT(*) FROM criterios_priorizacion").fetchone()[0]
            historicos = conn.execute("SELECT COUNT(*) FROM casos_historicos").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error as e:
        return JSONResponse(status_code=503, content={"status": "error", "detalle": str(e)})
    return {"status": "ok", "criterios_priorizacion": criterios, "casos_historicos": historicos}


@app.post("/tasks")
async def recibir_tarea(request: Request):
    # Primero se retiran los campos de identidad, despues se valida.
    try:
        crudo = await request.json()
    except Exception:
        return _respuesta(None, "failed", http=400, motivo_rechazo="El cuerpo no es JSON valido.")
    if not isinstance(crudo, dict):
        return _respuesta(None, "failed", http=400, motivo_rechazo="El cuerpo debe ser un objeto JSON.")

    task_id = crudo.get("task_id")
    log.info("task %s | submitted | %d caso(s)", task_id, len(crudo.get("casos") or []))

    descartados = _quitar_identidad(crudo)
    if descartados:
        log.warning("task %s | campos de identidad descartados: %s", task_id, ", ".join(descartados))

    try:
        tarea = TareaIn.model_validate(crudo)
    except Exception as exc:  # pydantic.ValidationError
        errores = getattr(exc, "errors", lambda: [])()
        motivo = _explicar_error(RequestValidationError(errores)) if errores else str(exc)
        log.warning("task %s | failed (validacion) | %s", task_id, motivo)
        return _respuesta(task_id, "failed", http=400, motivo_rechazo=motivo)

    # En un hilo aparte para no bloquear /health mientras corre el grafo.
    return await run_in_threadpool(_correr, tarea, descartados, dict(request.headers))


def _correr(tarea: TareaIn, descartados: list[str], encabezados: dict | None = None) -> JSONResponse:
    tid = str(tarea.task_id)

    incompletos = [
        f"{c.caso_id} sin {', '.join(k for k in ('tipo', 'plazo') if getattr(c, k) is None)}"
        for c in tarea.casos
        if c.tipo is None or c.plazo is None
    ]
    if incompletos:
        log.info("task %s | input_required | %s", tid, "; ".join(incompletos))
        return _respuesta(
            tid, "input_required",
            motivo_rechazo="Faltan datos para puntuar: " + "; ".join(incompletos),
        )

    # Sin peso vigente para un tipo, el especialista no puede resolver.
    fecha = tarea.fecha_referencia.isoformat()
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        try:
            pesos = _pesos_vigentes(conn, fecha)
        finally:
            conn.close()
    except sqlite3.Error as e:
        log.error("task %s | failed | base propia no disponible: %s", tid, e)
        return _respuesta(tid, "failed", http=503, motivo_rechazo="La base del especialista no esta disponible.")

    sin_peso = sorted({c.tipo for c in tarea.casos if c.tipo not in pesos})
    if sin_peso:
        motivo = f"La matriz de criterios no tiene pesos vigentes al {fecha} para: {', '.join(sin_peso)}."
        log.info("task %s | failed (sin pesos) | %s", tid, motivo)
        return _respuesta(tid, "failed", motivo_rechazo=motivo)

    log.info("task %s | working | puntuar -> redactar -> criticar", tid)
    estado_inicial = {
        "casos": [
            {
                "caso_id": c.caso_id,
                "tipo": c.tipo,
                "convocatoria_id": c.convocatoria_id,
                "plazo": c.plazo.isoformat(),
                "motivo": c.motivo,
            }
            for c in tarea.casos
        ],
        "fecha_referencia": fecha,
        "ciclo": 0,
        "max_ciclos": get_settings().max_ciclos_reflexion,
    }
    config = {
        "run_name": "agente2_triage",
        "tags": ["agente2", "a2a"],
        "metadata": {
            "task_id": tid,
            "n_casos": len(tarea.casos),
            "campos_identidad_descartados": descartados,
        },
    }
    # Traza distribuida: se cuelga de la traza del agente 1 si llegan los encabezados.
    padre = None
    if encabezados and "langsmith-trace" in {k.lower() for k in encabezados}:
        padre = {k.lower(): v for k, v in encabezados.items()}
    try:
        if padre:
            import langsmith as ls

            with ls.tracing_context(parent=padre):
                final = grafo.invoke(estado_inicial, config=config)
        else:
            final = grafo.invoke(estado_inicial, config=config)
    except Exception as e:
        log.exception("task %s | failed | error ejecutando el grafo", tid)
        return _respuesta(
            tid, "failed", http=500,
            motivo_rechazo=f"El especialista no pudo completar la tarea: {type(e).__name__}.",
        )

    r = final["resultado"]
    orden = " > ".join(f"{o['caso_id']}({o['score']})" for o in r["orden_prioridad"])
    log.info(
        "task %s | %s | validado=%s | ciclos=%s | %s",
        tid, r["estado"], r.get("validado"), final.get("ciclo"), orden,
    )
    return _respuesta(
        tid, r["estado"],
        validado=r.get("validado", False),
        orden_prioridad=r["orden_prioridad"],
        resumen=r["resumen"],
        motivo_rechazo=r.get("motivo_rechazo"),
    )
