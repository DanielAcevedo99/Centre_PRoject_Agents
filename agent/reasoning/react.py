"""Semana 5 — descomposicion de tareas con Plan-and-Execute (laboratorio 14)."""

import re
import unicodedata
from typing import Annotated, Literal
import operator

from langchain_core.messages import HumanMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field
from typing_extensions import TypedDict

from cli.config import get_settings
from observability.tracing import trazable

class Plan(BaseModel):
    """Salida estructurada del planner: evita parsear una lista en texto libre."""

    steps: list[str] = Field(
        description="Pasos secuenciales para completar la tarea, en orden."
    )


class ReplannerOutput(BaseModel):
    """Decision del replanner. Esquema plano: el modelo de 3B llena todos los campos."""

    is_done: bool = Field(
        description="True si la tarea esta completa y se puede dar una respuesta final."
    )
    updated_steps: list[str] = Field(
        description="Pasos restantes actualizados. Vacio si is_done es True."
    )
    final_response: str = Field(
        description="Respuesta final sintetizada. Vacio si is_done es False."
    )


class PlanExecuteState(TypedDict):
    """Estado del Plan-and-Execute. past_steps se acumula con operator.add;
    max_steps evita ciclos infinitos."""

    task: str
    plan: list[str]
    past_steps: Annotated[list[tuple[str, str]], operator.add]
    response: str
    max_steps: int


PLANNER_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "Eres un planificador experto para el Centro de Proyectos y "
        "Consultoria de la Universidad de los Alpes. Descompon la tarea en "
        "pasos secuenciales, claros y atomicos.\n\n"
        "Reglas:\n"
        "- Genera EXACTAMENTE 3 pasos. Ni mas ni menos.\n"
        "- Cada paso debe ser una accion concreta, no una sub-descomposicion.\n"
        "- Cada paso debe caber en 25 palabras. Se breve y directo.\n"
        "- Los pasos deben tener un orden logico: los pasos posteriores pueden "
        "depender de resultados anteriores.\n"
        "- Si un paso necesita informacion de una convocatoria o una politica, "
        "dilo explicitamente en la descripcion del paso.",
    ),
    ("human", "Tarea: {task}\n\nCrea un plan de 3 pasos."),
])

EXECUTOR_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "Eres un ejecutor experto. Tu trabajo es completar EXACTAMENTE UN "
        "paso de un plan de varios pasos, para el Centro de Proyectos de la "
        "Universidad de los Alpes.\n\n"
        "Recibiras:\n"
        "- La tarea original, como contexto.\n"
        "- Los resultados de los pasos ya completados.\n"
        "- El paso actual a ejecutar.\n\n"
        "Herramientas disponibles:\n{tools_disponibles}\n\n"
        "Reglas:\n"
        "- Ejecuta SOLO el paso actual, no te adelantes a pasos futuros.\n"
        "- Si el paso pide revisar, consultar o verificar algo sobre una "
        "convocatoria o una politica, LLAMA la herramienta correspondiente. "
        "Nunca respondas de memoria sobre esos temas.\n"
        "- Un paso que habla de politica, overhead, contrapartida, sectores "
        "restringidos o niveles de autorizacion se resuelve con "
        "`consultar_politica`, NO con `consultar_convocatoria`.\n"
        "- Pasa SIEMPRE el argumento como una sola cadena de texto entre "
        "comillas, con la pregunta completa.\n"
        "- Ejemplo: para el paso \"Verifica si el Centro cumple con la politica "
        "de participacion sobre overhead y contrapartida\" la llamada correcta "
        "es consultar_politica con "
        "{{\"pregunta\": \"politica de participacion sobre overhead y contrapartida\"}}.\n"
        "- Ejemplo: para el paso \"Revisa que exige la convocatoria CONV-006\" la "
        "llamada correcta es consultar_convocatoria con "
        "{{\"pregunta\": \"que exige la convocatoria CONV-006\"}}.\n"
        "- Si el paso pide concluir, decidir, recomendar o sintetizar a partir "
        "de los resultados anteriores, NO llames ninguna herramienta: responde "
        "en prosa usando unicamente lo que ya aparece en 'Pasos completados "
        "hasta ahora'.\n"
        "- Si el paso hace referencia a un resultado anterior, usalo "
        "explicitamente.\n"
        "- Se completo: tu resultado sera el insumo del siguiente paso.",
    ),
    (
        "human",
        "Tarea original: {task}\n\n"
        "Pasos completados hasta ahora:\n{past_steps_context}\n\n"
        "Paso actual a ejecutar: {current_step}\n\n"
        "Ejecuta este paso y devuelve un resultado completo y detallado."
        "{nudge}",
    ),
])

REPLANNER_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "Eres un gestor de tareas experto. Revisa el progreso de una tarea "
        "compleja y decide que hacer a continuacion.\n\n"
        "Recibiras la tarea original, los pasos completados con sus "
        "resultados, y el plan restante.\n\n"
        "Tu decision:\n"
        "- Si la tarea esta COMPLETAMENTE resuelta con los resultados "
        "actuales: is_done=true, y final_response con una sintesis completa "
        "y coherente para el usuario.\n"
        "- Si falta trabajo O el plan restante debe actualizarse: "
        "is_done=false, con updated_steps con los pasos revisados.\n\n"
        "Solo marca is_done=true cuando TODAS las partes esenciales de la "
        "tarea original fueron atendidas.",
    ),
    (
        "human",
        "Tarea original: {task}\n\n"
        "Pasos completados:\n{past_steps_context}\n\n"
        "Plan restante:\n{remaining_plan_text}\n\n"
        "Revisa el progreso y decide: ¿terminamos, o continuamos?",
    ),
])


def _past_steps_context(past_steps: list[tuple[str, str]]) -> str:
    if not past_steps:
        return "Ningun paso completado todavia."
    return "\n\n".join(
        f"Paso {i + 1}: {paso}\nResultado: {resultado}"
        for i, (paso, resultado) in enumerate(past_steps)
    )


PALABRAS_DE_SINTESIS = (
    "concluye", "concluir", "conclusion",
    "sintetiza", "sintetizar", "sintesis",
    "recomienda", "recomendar", "recomendacion",
    "decide", "decidir", "determina", "determinar",
    "resume", "resumir",
    "basandote", "con base en los resultados", "a partir de los resultados",
)


def _es_paso_de_sintesis(paso: str) -> bool:
    """True si el paso cierra el plan. Esos pasos se invocan sin tools vinculadas."""
    plano = unicodedata.normalize("NFKD", paso.lower()).encode("ascii", "ignore").decode()
    return any(palabra in plano for palabra in PALABRAS_DE_SINTESIS)


def build_reasoning_graph(tools: list | None = None, max_steps: int = 6):
    """Compila el grafo Plan-and-Execute. max_steps es la red de seguridad."""
    if tools is None:
        from agent.tools import get_local_tools

        tools = get_local_tools()

    settings = get_settings()
    llm = ChatOllama(
        model=settings.ollama_model,
        base_url=settings.ollama_base_url,
        temperature=0,
        num_ctx=settings.ollama_num_ctx,
    )

    planner_chain = PLANNER_PROMPT | llm.with_structured_output(Plan)
    replanner_chain = REPLANNER_PROMPT | llm.with_structured_output(ReplannerOutput)
    llm_con_tools = llm.bind_tools(tools) if tools else llm
    tools_por_nombre = {t.name: t for t in tools} if tools else {}
    catalogo_tools = "\n".join(
        f"- {t.name}: {(t.description or '').split(chr(10))[0]}" for t in tools
    ) or "- (ninguna)"

    def _sintetizar_respuesta(task: str, past_steps: list[tuple[str, str]]) -> str:
        contexto = _past_steps_context(past_steps)
        prompt = (
            "Completaste todos los pasos de la siguiente tarea. Escribe una "
            "respuesta final clara y concisa que sintetice los resultados.\n\n"
            f"Tarea: {task}\n\nPasos completados:\n{contexto}\n\nRespuesta final:"
        )
        return llm.invoke([HumanMessage(content=prompt)]).content

    @trazable("nodo_planner")
    def planner(estado: PlanExecuteState) -> dict:
        plan = planner_chain.invoke({"task": estado["task"]})
        return {"plan": plan.steps}

    def _despachar(respuesta) -> str:
        """Resultado del paso: la salida de las tools o, si no hubo, el texto del modelo."""
        if not getattr(respuesta, "tool_calls", None):
            return (respuesta.content or "").strip()

        resultados = []
        for llamada in respuesta.tool_calls:
            tool_fn = tools_por_nombre.get(llamada["name"])
            if tool_fn is None:
                resultados.append(f"Error: herramienta '{llamada['name']}' no encontrada.")
                continue
            try:
                resultados.append(str(tool_fn.invoke(llamada["args"])))
            except Exception as exc:  # noqa: BLE001
                resultados.append(f"Error ejecutando {llamada['name']}: {exc}")
        return "\n".join(resultados).strip()

    @trazable("nodo_executor")
    def executor(estado: PlanExecuteState) -> dict:
        paso_actual = estado["plan"][0]
        plan_restante = estado["plan"][1:]
        contexto = _past_steps_context(estado.get("past_steps", []))

        de_sintesis = _es_paso_de_sintesis(paso_actual)
        cadena = EXECUTOR_PROMPT | (llm if de_sintesis else llm_con_tools)
        entrada = {
            "task": estado["task"],
            "past_steps_context": contexto,
            "current_step": paso_actual,
            "tools_disponibles": catalogo_tools,
            "nudge": "",
        }
        resultado_paso = _despachar(cadena.invoke(entrada))

        # Ollama descarta en silencio un tool call mal formado: el reintento cambia el prompt.
        if not resultado_paso:
            resultado_paso = _despachar(cadena.invoke({
                **entrada,
                "nudge": (
                    "\n\nIMPORTANTE: tu respuesta anterior quedo vacia. Responde "
                    "en prosa, usando unicamente los resultados de los pasos "
                    "anteriores."
                    if de_sintesis else
                    "\n\nIMPORTANTE: tu respuesta anterior quedo vacia. Para este "
                    "paso DEBES llamar exactamente una herramienta de la lista, con "
                    "su argumento como cadena de texto. No respondas en prosa."
                ),
            }))

        # Fallo explicito en vez de cadena vacia, para que el replanner lo vea.
        if not resultado_paso:
            resultado_paso = (
                "PASO SIN RESULTADO: el modelo no produjo texto ni llamo ninguna "
                "herramienta, ni siquiera al reintentar. La informacion de este "
                "paso NO fue consultada y no debe darse por conocida."
            )

        return {"past_steps": [(paso_actual, resultado_paso)], "plan": plan_restante}

    @trazable("nodo_replanner")
    def replanner(estado: PlanExecuteState) -> dict:
        past_steps = estado.get("past_steps", [])
        plan_restante = estado.get("plan", [])
        limite = estado.get("max_steps", max_steps)

        if len(past_steps) >= limite:
            return {"response": _sintetizar_respuesta(estado["task"], past_steps)}

        if not plan_restante:
            return {"response": _sintetizar_respuesta(estado["task"], past_steps)}

        contexto = _past_steps_context(past_steps)
        texto_restante = "\n".join(f"- {paso}" for paso in plan_restante)

        salida = replanner_chain.invoke({
            "task": estado["task"],
            "past_steps_context": contexto,
            "remaining_plan_text": texto_restante,
        })

        if salida.is_done:
            if not salida.final_response.strip():
                return {"response": _sintetizar_respuesta(estado["task"], past_steps)}
            return {"response": salida.final_response}

        if not salida.updated_steps:
            return {"plan": plan_restante}

        limpios = [
            re.sub(r"^[\d]+\.\s*|^[-*]\s*", "", s).strip()
            for s in salida.updated_steps
            if s.strip()
        ]
        return {"plan": limpios if limpios else plan_restante}

    def enrutar_despues_de_replanner(estado: PlanExecuteState) -> Literal["executor", "__end__"]:
        if estado.get("response"):
            return "__end__"
        if not estado.get("plan"):
            return "__end__"
        return "executor"

    grafo = StateGraph(PlanExecuteState)
    grafo.add_node("planner", planner)
    grafo.add_node("executor", executor)
    grafo.add_node("replanner", replanner)

    grafo.add_edge(START, "planner")
    grafo.add_edge("planner", "executor")
    grafo.add_edge("executor", "replanner")
    grafo.add_conditional_edges(
        "replanner",
        enrutar_despues_de_replanner,
        {"executor": "executor", "__end__": END},
    )

    return grafo.compile()
