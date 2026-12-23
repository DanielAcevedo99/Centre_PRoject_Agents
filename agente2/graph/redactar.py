"""Nodo 'redactar' del Agente 2 """

from langchain_core.messages import HumanMessage
from langchain_ollama import ChatOllama

from agente2.config import get_settings

PROMPT_REDACCION = (
    "Eres el redactor del Agente de Triage de Convocatorias Escaladas, del "
    "Centro de Proyectos de la Universidad de los Alpes. Recibes una lista "
    "de casos escalados YA ordenados por prioridad, con su score y los "
    "datos que lo sustentan. Tu unico trabajo es escribir un resumen "
    "narrativo claro para un directivo.\n\n"
    "Reglas estrictas:\n"
    "- Menciona TODOS los casos del lote, uno por uno, en el orden dado. "
    "No omitas ninguno.\n"
    "- Para cada caso, di por que quedo en esa posicion: usa el numero de "
    "dias restantes y, si tiene precedentes negativos en el historico, "
    "menciona que existen precedentes.\n"
    "- No inventes datos que no esten en la lista. No cambies el orden. "
    "No agregues casos que no aparezcan en la lista.\n"
    "- Se conciso: un parrafo breve por caso, y un cierre de una linea con "
    "la recomendacion de por donde empezar.\n"
)


def _formatear_casos(casos_puntuados: list[dict]) -> str:
    lineas = []
    for c in casos_puntuados:
        precedente = (
            f"con {c['precedentes_negativos']} precedente(s) negativo(s) en el historico"
            if c["precedentes_negativos"] > 0
            else "sin precedentes negativos en el historico"
        )
        lineas.append(
            f"- {c['caso_id']} (tipo: {c['tipo']}, convocatoria: {c['convocatoria_id']}): "
            f"score {c['score']} (base {c['score_base']} + ajuste {c['ajuste']}), "
            f"{c['dias_restantes']} dias restantes, {precedente}."
        )
    return "\n".join(lineas)


def redactar_resumen(casos_puntuados: list[dict], critica_previa: dict | None = None) -> str:
    """Genera el resumen o lo corrige segun la critica previa."""
    settings = get_settings()
    llm = ChatOllama(
        model=settings.ollama_model,
        base_url=settings.ollama_base_url,
        temperature=0,
        num_ctx=settings.ollama_num_ctx,
    )

    casos_texto = _formatear_casos(casos_puntuados)

    if critica_previa:
        instruccion = (
            f"{PROMPT_REDACCION}\n\n"
            f"Casos ya priorizados:\n{casos_texto}\n\n"
            f"Ya escribiste una version de este resumen y un critico encontro "
            f"un defecto: {critica_previa.get('diagnostico', '')}\n"
            f"Sugerencia para corregirlo: {critica_previa.get('sugerencia', '')}\n\n"
            f"Escribe una version corregida que resuelva ese defecto especifico, "
            f"conservando lo que ya estaba bien."
        )
    else:
        instruccion = f"{PROMPT_REDACCION}\n\nCasos ya priorizados:\n{casos_texto}\n\nEscribe el resumen."

    respuesta = llm.invoke([HumanMessage(content=instruccion)])
    return respuesta.content.strip()
