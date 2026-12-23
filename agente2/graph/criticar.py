"""Nodo 'criticar' del Agente 2 """

import re

from langchain_core.messages import HumanMessage
from langchain_ollama import ChatOllama
from pydantic import BaseModel, Field

from agente2.config import get_settings

UMBRAL_ACEPTACION = 0.75


class CriticaLLM(BaseModel):
    """Juicio de redaccion que el codigo no puede verificar."""

    score: float = Field(description="Entre 0.0 y 1.0. Que tan clara, fiel y concisa es la redaccion.")
    diagnostico: str = Field(description="Que defecto de redaccion encontro, si hay alguno.")
    sugerencia: str = Field(description="Como corregir ese defecto especifico. Vacio si no hay defecto.")


PROMPT_CRITICA = (
    "Eres el critico del Agente de Triage. NO evalues si el orden es correcto "
    "ni si faltan casos -- eso ya se verifico por separado. Evalua SOLO la "
    "calidad de la redaccion contra estos tres criterios:\n\n"
    "1. Fidelidad: el resumen no debe inventar datos (numeros, dias, "
    "precedentes) que no aparezcan en la lista de casos puntuados.\n"
    "2. Concision: cada caso debe explicarse en pocas frases, sin relleno.\n"
    "3. Claridad de la recomendacion: debe quedar claro por cual caso "
    "empezar y por que.\n\n"
    "Si el resumen cumple los tres, da un score alto (0.9 o mas) y deja "
    "sugerencia vacia. Si falla alguno, score bajo y sugerencia concreta."
)


def _cobertura_y_orden(resumen: str, casos_puntuados: list[dict]) -> dict | None:
    """Cobertura y orden en codigo. Devuelve la critica de fallo o None."""
    ids_esperados = [c["caso_id"] for c in casos_puntuados]

    faltantes = [cid for cid in ids_esperados if cid not in resumen]
    if faltantes:
        return {
            "score": 0.0,
            "diagnostico": f"El resumen omite el/los caso(s): {', '.join(faltantes)}.",
            "sugerencia": f"Agrega un parrafo para cada caso faltante: {', '.join(faltantes)}.",
        }

    posiciones = [(cid, resumen.index(cid)) for cid in ids_esperados]
    orden_encontrado = [cid for cid, _ in sorted(posiciones, key=lambda x: x[1])]
    if orden_encontrado != ids_esperados:
        return {
            "score": 0.0,
            "diagnostico": (
                f"El orden en el texto ({', '.join(orden_encontrado)}) no coincide con "
                f"el orden de prioridad calculado ({', '.join(ids_esperados)})."
            ),
            "sugerencia": f"Reordena el resumen para que siga exactamente: {', '.join(ids_esperados)}.",
        }

    return None


def criticar_resumen(resumen: str, casos_puntuados: list[dict]) -> dict:
    """Primero cobertura y orden en codigo; si pasan, el LLM juzga la redaccion."""
    fallo_determinista = _cobertura_y_orden(resumen, casos_puntuados)
    if fallo_determinista is not None:
        return fallo_determinista

    settings = get_settings()
    llm = ChatOllama(
        model=settings.ollama_model,
        base_url=settings.ollama_base_url,
        temperature=0,
        num_ctx=settings.ollama_num_ctx,
    )
    cadena = llm.with_structured_output(CriticaLLM)

    ids_y_scores = "\n".join(f"- {c['caso_id']}: score {c['score']}" for c in casos_puntuados)
    instruccion = (
        f"{PROMPT_CRITICA}\n\n"
        f"Scores de referencia (para verificar fidelidad):\n{ids_y_scores}\n\n"
        f"Resumen a evaluar:\n{resumen}"
    )

    salida: CriticaLLM = cadena.invoke([HumanMessage(content=instruccion)])
    return {
        "score": salida.score,
        "diagnostico": salida.diagnostico,
        "sugerencia": salida.sugerencia,
    }


def aprueba(critica: dict) -> bool:
    return critica["score"] >= UMBRAL_ACEPTACION
