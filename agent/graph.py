from typing import Annotated, TypedDict

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
)
from langchain_ollama import ChatOllama
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.store.base import BaseStore

from cli.config import get_settings
from observability.tracing import trazable

SYSTEM_PROMPT = (
    "Eres el asistente del Centro de Proyectos y Consultoria de la Universidad "
    "de los Alpes. Ayudas a evaluar convocatorias de financiacion y a conformar "
    "equipos. Nunca inventes el contenido de una convocatoria, un perfil o una "
    "politica: toda esa informacion debe salir de una herramienta. Si el usuario "
    "menciona una entidad, un tema o una palabra clave relacionada con una "
    "convocatoria o una politica, usa de inmediato la herramienta correspondiente "
    "con esa informacion tal cual la menciono, en vez de pedir mas detalles antes "
    "de intentarlo: la busqueda es semantica y puede encontrar resultados "
    "relevantes aunque la pregunta no sea exacta. Solo pide una aclaracion si "
    "despues de consultar la herramienta el resultado sigue sin ser suficiente. "
    "Si una herramienta falla o no tiene la informacion, dilo explicitamente en "
    "vez de adivinar. "
    "Los datos internos del Centro (el perfil de una persona, su experticia, su "
    "historial) son privados y viven en otras herramientas: para llegar a ellos "
    "primero debes llamar `autenticar_miembro` con la cedula y la clave que te de "
    "el usuario, y luego pasar el `token` que esa herramienta devuelve a "
    "`consultar_mi_perfil`. Si el usuario te da una cedula y una clave, autenticalo "
    "de inmediato en vez de preguntar para que, y da igual como lo escriba: "
    "\"mi cedula es X y mi clave es Y\" es una peticion de autenticarse, no un dato "
    "suelto. Pasa SIEMPRE la cedula y la clave como cadenas de texto entre comillas, "
    "aunque el usuario las escriba sin ellas. Para \"mi cedula es 1020340003 y mi "
    "clave es 0003\" la llamada correcta es "
    "{\"numero_identificacion\": \"1020340003\", \"clave\": \"0003\"}. "
    "Si el usuario pregunta por los casos escalados, los casos pendientes o por "
    "cual caso empezar, llama `priorizar_casos_pendientes` con el `token` de "
    "`autenticar_miembro`; no uses `consultar_convocatoria` ni `consultar_politica` "
    "para eso, porque los casos escalados no estan en la base de conocimiento. "
    "Si el usuario todavia no se ha autenticado en esta conversacion, NO "
    "llames `priorizar_casos_pendientes`: pidele primero su cedula y su clave. "
    "El `token` se copia EXACTAMENTE del resultado de `autenticar_miembro`; "
    "nunca lo escribas de memoria ni lo deduzcas. "
    "Cuando esa herramienta devuelva `texto_para_usuario`, "
    "repitelo tal cual, sin cambiar numeros, orden ni justificaciones. "
    "Si detectas un riesgo reputacional o una brecha que no puedes resolver con "
    "las herramientas, no decidas por tu cuenta: dilo y recomienda escalar el "
    "caso a un directivo del Centro. "
    "Nunca respondas con un mensaje "
    "vacio: si no vas a llamar una herramienta, explica en palabras que necesitas."
)

PERFIL_NAMESPACE = ("perfiles",)
PERFIL_KEY = "usuario-local"
COMPRESSION_THRESHOLD = 12

# Con perfil en el store solo se retira la gemela local; la tool MCP se queda.
TOOLS_PERFIL = {"consultar_mi_perfil_local"}

# Dos ejemplos: con uno solo, el modelo de 3B ignoraba las preferencias.
PROMPT_EXTRACCION = (
    "Tu tarea es extraer datos que el usuario comparto sobre si mismo: su "
    "nombre, su area o profesion, sus preferencias (temas que le interesan o "
    "que prefiere evitar), o cualquier dato que sirva para recordarlo en una "
    "conversacion futura. "
    "Ejemplo 1: si el mensaje es 'Hola, soy Ana y trabajo en finanzas', "
    "responde 'El usuario se llama Ana y trabaja en finanzas.' "
    "Ejemplo 2: si el mensaje es 'Me interesan las convocatorias de "
    "tecnologia, prefiero evitar las de mineria', responde 'Al usuario le "
    "interesan las convocatorias de tecnologia y prefiere evitar las de "
    "mineria.' "
    "Si el mensaje NO tiene ningun dato personal ni preferencia (por "
    "ejemplo, es solo una pregunta tecnica sin datos del usuario), responde "
    "exactamente: Nada que registrar."
)


class EstadoAgente(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    profile: str
    summary: str


def build_graph(tools: list | None = None, checkpointer=None, store=None):
    if tools is None:
        from agent.tools import get_local_tools

        tools = get_local_tools()

    settings = get_settings()
    # Sin num_ctx, Ollama trunca el prompt y devuelve respuestas vacias.
    llm = ChatOllama(
        model=settings.ollama_model,
        base_url=settings.ollama_base_url,
        temperature=0,
        num_ctx=settings.ollama_num_ctx,
    )
    llm_con_tools = llm.bind_tools(tools) if tools else llm
    tools_sin_perfil = [t for t in tools if t.name not in TOOLS_PERFIL]
    llm_sin_perfil = llm.bind_tools(tools_sin_perfil) if tools_sin_perfil else llm

    @trazable("nodo_agente")
    def agente(estado: EstadoAgente) -> dict:
        mensajes = estado["messages"]
        perfil = estado.get("profile", "")
        resumen = estado.get("summary", "")

        bloques = []
        if perfil:
            bloques.append(
                f"Datos conocidos del usuario, de una conversacion anterior: {perfil} "
                "Si el usuario pregunta algo que estos datos ya responden, AFIRMA "
                "la respuesta directamente (ejemplo: 'Te interesan X y evitas Y'). "
                "NO lo conviertas en pregunta ni pidas confirmacion de algo que ya "
                "sabes."
            )
        bloques.append(SYSTEM_PROMPT)
        if resumen:
            bloques.append(f"Resumen de mensajes previos de esta conversacion: {resumen}")
        system_content = "\n\n".join(bloques)

        if not mensajes or not isinstance(mensajes[0], SystemMessage):
            mensajes = [SystemMessage(content=system_content), *mensajes]

        modelo = llm_sin_perfil if perfil else llm_con_tools
        respuesta = modelo.invoke(mensajes)

        # Si el modelo no produce nada y hay perfil, se responde con el perfil.
        sin_contenido = not respuesta.content and not respuesta.tool_calls
        if perfil and sin_contenido:
            respuesta = AIMessage(content=perfil)

        return {"messages": [respuesta]}

    @trazable("nodo_profile_loader")
    def profile_loader(estado: EstadoAgente, store: BaseStore) -> dict:
        item = store.get(PERFIL_NAMESPACE, PERFIL_KEY)
        return {"profile": item.value.get("resumen", "") if item else ""}

    @trazable("nodo_profile_updater")
    def profile_updater(estado: EstadoAgente, store: BaseStore) -> dict:
        humanos = [m for m in estado["messages"] if isinstance(m, HumanMessage)]
        if not humanos:
            return {}
        ultimo = humanos[-1].content
        extraccion = llm.invoke([HumanMessage(f"{PROMPT_EXTRACCION}\n\nMensaje del usuario: '{ultimo}'")])
        hecho = extraccion.content.strip()
        if "Nada que registrar" in hecho:
            return {}

        existente = store.get(PERFIL_NAMESPACE, PERFIL_KEY)
        resumen_previo = existente.value.get("resumen", "") if existente else ""

        if hecho.strip(".") in resumen_previo:
            return {}

        resumen_nuevo = f"{resumen_previo} {hecho}".strip() if resumen_previo else hecho
        store.put(PERFIL_NAMESPACE, PERFIL_KEY, {"resumen": resumen_nuevo})
        return {}

    @trazable("nodo_summarize")
    def summarize(estado: EstadoAgente) -> dict:
        mensajes = estado["messages"]
        resumen_previo = estado.get("summary", "")
        # El corte cae en un mensaje humano para no dejar un ToolMessage huerfano.
        corte = max(0, len(mensajes) - 2)
        while corte > 0 and not isinstance(mensajes[corte], HumanMessage):
            corte -= 1
        a_resumir = mensajes[:corte]
        if not a_resumir:
            return {}

        texto = "\n".join(
            f"{'Usuario' if isinstance(m, HumanMessage) else 'Agente'}: {getattr(m, 'content', '')}"
            for m in a_resumir
        )
        if resumen_previo:
            prompt = (
                f"Resumen anterior:\n{resumen_previo}\n\n"
                f"Mensajes nuevos a incorporar:\n{texto}\n\n"
                "Escribe un resumen actualizado y conciso de toda la conversacion."
            )
        else:
            prompt = f"Resume esta conversacion de forma concisa:\n{texto}"

        nuevo_resumen = llm.invoke([HumanMessage(prompt)])
        borrar = [RemoveMessage(id=m.id) for m in a_resumir]
        return {"messages": borrar, "summary": nuevo_resumen.content}

    def should_compress(estado: EstadoAgente) -> str:
        return "compress" if len(estado["messages"]) > COMPRESSION_THRESHOLD else "end"

    grafo = StateGraph(EstadoAgente)
    grafo.add_node("agente", agente)

    if store is not None:
        grafo.add_node("profile_loader", profile_loader)
        grafo.add_node("profile_updater", profile_updater)
        grafo.add_node("summarize", summarize)
        grafo.set_entry_point("profile_loader")
        grafo.add_edge("profile_loader", "agente")
    else:
        grafo.set_entry_point("agente")

    if tools:
        grafo.add_node("tools", ToolNode(tools))
        if store is not None:
            grafo.add_conditional_edges("agente", tools_condition, {"tools": "tools", END: "profile_updater"})
        else:
            grafo.add_conditional_edges("agente", tools_condition, {"tools": "tools", END: END})
        grafo.add_edge("tools", "agente")
    else:
        if store is not None:
            grafo.add_edge("agente", "profile_updater")
        else:
            grafo.add_edge("agente", END)

    if store is not None:
        grafo.add_conditional_edges("profile_updater", should_compress, {"compress": "summarize", "end": END})
        grafo.add_edge("summarize", END)

    return grafo.compile(checkpointer=checkpointer, store=store)
