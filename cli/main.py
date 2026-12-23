"""CLI del agente: chat, hilos, plan, config, herramientas, probar-tool, reset-casos, version."""

import asyncio
import json
import uuid
from importlib.metadata import PackageNotFoundError, version as pkg_version

import click
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from cli import ui
from cli.config import get_settings


@click.group()
def cli():
    """Agente del curso MISW4412 — Fundamentos de Agentes de IA."""


@cli.command()
def version():
    """Version instalada del proyecto."""
    try:
        click.echo(pkg_version("misw4412-agente"))
    except PackageNotFoundError:
        click.echo("0.1.0 (sin instalar; use pip install -e .)")


@cli.command()
def config():
    """Configuracion vigente del agente."""
    settings = get_settings()
    click.echo(f"modelo Ollama    : {settings.ollama_model}")
    click.echo(f"Ollama URL       : {settings.ollama_base_url}")
    click.echo(f"contexto (num_ctx): {settings.ollama_num_ctx}")
    click.echo(f"API empresarial  : {settings.api_base_url}")
    click.echo(f"RAG (conocimiento): {settings.rag_base_url} · coleccion {settings.rag_collection}")
    click.echo(f"caso de negocio  : {settings.caso_negocio}")
    click.echo(f"grupo            : {settings.grupo}")
    click.echo(f"LangSmith activo : {settings.langsmith_tracing}")


async def _reunir_tools(usar_mcp: bool) -> list:
    from agent.mcp_client import load_mcp_tools_safe
    from agent.tools import get_local_tools

    try:
        tools = get_local_tools()
    except NotImplementedError:
        tools = []
    if usar_mcp:
        mcp_tools, error_mcp = await load_mcp_tools_safe()
        if error_mcp:
            ui.aviso(f"Servidor MCP no disponible ({error_mcp}). Continuando solo con tools locales.")
        tools = tools + mcp_tools
    return tools


@cli.command()
@click.option("--sin-mcp", is_flag=True, help="No conectar el servidor MCP (solo tools locales).")
def herramientas(sin_mcp: bool):
    """Lista las herramientas que el agente tiene disponibles."""
    tools = asyncio.run(_reunir_tools(usar_mcp=not sin_mcp))
    if not tools:
        ui.aviso("Todavia no hay herramientas. Implementelas en la semana 2 (agent/tools.py y mcp_server/server.py).")
        return
    for tool in tools:
        descripcion = (tool.description or "").split("\n")[0]
        click.echo(f"- {tool.name}: {descripcion}")


@cli.command(name="probar-tool")
@click.argument("nombre")
@click.argument("argumentos", default="{}")
@click.option("--sin-mcp", is_flag=True, help="Buscar solo entre las tools locales.")
def probar_tool(nombre: str, argumentos: str, sin_mcp: bool):
    """Invoca una tool directamente (sin LLM), util para probar el acceso a la API."""

    async def _run():
        tools = await _reunir_tools(usar_mcp=not sin_mcp)
        tool = next((t for t in tools if t.name == nombre), None)
        if tool is None:
            disponibles = ", ".join(t.name for t in tools)
            raise click.ClickException(f"Tool '{nombre}' no existe. Disponibles: {disponibles}")
        try:
            args = json.loads(argumentos)
        except json.JSONDecodeError as exc:
            raise click.ClickException(f"Argumentos invalidos (deben ser JSON): {exc}")
        resultado = await tool.ainvoke(args)
        click.echo(resultado if isinstance(resultado, str) else json.dumps(resultado, indent=2, ensure_ascii=False))

    asyncio.run(_run())


async def _ejecutar_plan(tarea: str, max_steps: int = 6, thread_id: str | None = None) -> None:
    """Corre el Plan-and-Execute. Solo tools locales: el executor es sincrono."""
    from agent.reasoning.react import build_reasoning_graph

    settings = get_settings()
    grafo = build_reasoning_graph(max_steps=max_steps)

    run_config = {
        "run_name": f"plan:{settings.caso_negocio}",
        "tags": [settings.caso_negocio, f"grupo-{settings.grupo}", "plan-and-execute"],
        "metadata": {
            "caso": settings.caso_negocio,
            "grupo": settings.grupo,
            "patron": "plan-and-execute",
            "max_steps": max_steps,
            "thread_id": thread_id,
        },
    }

    estado_inicial = {
        "task": tarea,
        "plan": [],
        "past_steps": [],
        "response": "",
        "max_steps": max_steps,
    }

    ui.aviso(f"Descomponiendo la tarea (limite de {max_steps} pasos)…")
    ejecutados = 0
    try:
        async for update in grafo.astream(estado_inicial, config=run_config, stream_mode="updates"):
            for nodo, salida in update.items():
                if not salida:
                    continue
                if nodo == "planner":
                    ui.plan_generado(salida.get("plan", []))
                elif nodo == "executor":
                    for paso, resultado in salida.get("past_steps", []):
                        ejecutados += 1
                        ui.paso_ejecutado(ejecutados, paso, str(resultado))
                elif nodo == "replanner":
                    if salida.get("response"):
                        ui.respuesta_agente(salida["response"])
                    else:
                        ui.replan(salida.get("plan", []))
    except Exception as exc:  # noqa: BLE001 — el REPL no debe morir por un plan fallido
        ui.error(f"Fallo la descomposicion de la tarea: {exc}")
        ui.aviso(f"Verifique que Ollama esta corriendo ({settings.ollama_base_url}).")


@cli.command()
@click.option("--limite", default=20, show_default=True, help="Cuantas conversaciones listar.")
def hilos(limite: int):
    """Lista las conversaciones guardadas y cuantos mensajes tiene cada una."""
    from agent.memory.checkpointer import DB_PATH, build_checkpointer

    checkpointer = build_checkpointer()
    ultimos: dict[str, int] = {}
    for tupla in checkpointer.list(None):
        hilo = tupla.config["configurable"]["thread_id"]
        if hilo in ultimos:
            continue  # list() viene del mas reciente al mas antiguo
        mensajes = tupla.checkpoint.get("channel_values", {}).get("messages", [])
        ultimos[hilo] = len(mensajes)

    if not ultimos:
        ui.aviso(f"No hay conversaciones guardadas en {DB_PATH}.")
        return

    click.echo(f"memoria: {DB_PATH}")
    for hilo, cantidad in list(ultimos.items())[:limite]:
        click.echo(f"- {hilo}: {cantidad} mensajes")


@cli.command()
@click.argument("tarea")
@click.option(
    "--max-steps",
    default=6,
    show_default=True,
    help="Limite duro de pasos ejecutados: la red de seguridad contra ciclos infinitos.",
)
def plan(tarea: str, max_steps: int):
    """Resuelve una tarea de varios pasos con descomposicion explicita (semana 5)."""
    asyncio.run(_ejecutar_plan(tarea, max_steps=max_steps))


@cli.command(name="reset-casos")
def reset_casos():
    """Vuelve a sembrar casos_escalados con plazos relativos a hoy."""
    from agent import casos

    n = casos.sembrar(reset=True)
    ui.aviso(f"casos_escalados re-sembrada con {n} casos en {casos.DB_PATH}")
    for c in casos.listar_pendientes():
        ui.console.print(f"  {c['caso_id']}  {c['tipo']:<20} vence {c['plazo']}")


def _contenido_tool(mensaje: ToolMessage) -> dict:
    try:
        dato = json.loads(mensaje.content) if isinstance(mensaje.content, str) else mensaje.content
    except (TypeError, ValueError):
        return {}
    return dato if isinstance(dato, dict) else {}


async def _intervencion_humana(session) -> None:
    """Intervencion humana: el directivo elige el caso y confirma la escritura."""
    from prompt_toolkit.patch_stdout import patch_stdout

    from agent import a2a_client, casos

    decision = a2a_client.tomar_priorizacion_pendiente()
    if not decision or not decision.get("cedula"):
        return
    disponibles = decision["casos"]
    with patch_stdout():
        elegido = (await session.prompt_async(
            f"¿Que caso va a atender? ({', '.join(disponibles)} o Enter para omitir): "
        )).strip().upper()
    if not elegido:
        ui.aviso("Sin cambios en casos_escalados.")
        return
    if elegido not in disponibles:
        ui.aviso(f"{elegido} no esta en la lista priorizada. Sin cambios.")
        return
    if disponibles[elegido].get("tipo") == "riesgo_reputacional":
        ui.aviso(
            f"{elegido} es de riesgo reputacional: llevarlo o no al comite es una decision "
            "institucional suya, el sistema no la toma."
        )
    with patch_stdout():
        ok = (await session.prompt_async(
            f"Esto marca {elegido} como revisado y no se puede deshacer. ¿Confirma? (s/n): "
        )).strip().lower()
    if ok not in ("s", "si", "sí"):
        ui.aviso("Cancelado. Sin cambios en casos_escalados.")
        return
    resultado = casos.marcar_revisado(elegido, decision["cedula"])
    if "error" in resultado:
        ui.error(resultado["error"])
    else:
        ui.console.print(f"[green]✓ {elegido} marcado como revisado por {decision['cedula']}[/green]")


@cli.command()
@click.option("--sin-mcp", is_flag=True, help="No conectar el servidor MCP (solo tools locales).")
@click.option(
    "--thread",
    "thread_id",
    default=None,
    help="Reanuda una conversacion existente por su thread_id. Sin el flag se abre una nueva.",
)
def chat(sin_mcp: bool, thread_id: str | None):
    """Conversacion interactiva con el agente."""
    asyncio.run(_chat(usar_mcp=not sin_mcp, thread_id=thread_id))


async def _chat(usar_mcp: bool, thread_id: str | None = None):
    from prompt_toolkit import PromptSession
    from prompt_toolkit.patch_stdout import patch_stdout

    from agent.graph import build_graph

    settings = get_settings()
    ui.banner(settings)

    tools = await _reunir_tools(usar_mcp)

    checkpointer = None
    store = None
    try:
        from agent.memory.async_compat import AsyncCompatCheckpointer
        from agent.memory.checkpointer import build_checkpointer

        checkpointer = AsyncCompatCheckpointer(build_checkpointer())
    except NotImplementedError:
        ui.aviso("Memoria de corto plazo no implementada todavia (semana 4). Corriendo sin persistencia.")
    try:
        from agent.memory.store import build_store

        store = build_store()
    except NotImplementedError:
        ui.aviso("Memoria de largo plazo no implementada todavia (semana 4). Corriendo sin perfil.")

    try:
        graph = build_graph(tools=tools, checkpointer=checkpointer, store=store)
    except NotImplementedError:
        ui.error("El agente todavia no esta implementado.")
        ui.aviso("Implemente build_graph en agent/graph.py (semana 2) y vuelva a intentarlo.")
        return

    thread_id = thread_id or str(uuid.uuid4())
    ui.aviso(f"thread_id de esta conversacion: {thread_id}")

    turno = 0
    session = PromptSession()

    while True:
        try:
            with patch_stdout():
                texto = (await session.prompt_async(ui.prompt_symbol())).strip()
        except (EOFError, KeyboardInterrupt):
            break

        if not texto:
            continue
        if texto in ("/salir", "/exit"):
            break
        if texto == "/nueva":
            # Nuevo thread_id; la conversacion anterior se puede reanudar.
            anterior = thread_id
            thread_id = str(uuid.uuid4())
            turno = 0
            ui.aviso(f"Conversacion nueva: {thread_id} (la anterior, {anterior}, queda guardada)")
            continue
        if texto.startswith("/plan"):
            tarea = texto[len("/plan"):].strip()
            if not tarea:
                ui.aviso("Uso: /plan <tarea de varios pasos>")
                continue
            await _ejecutar_plan(tarea, thread_id=thread_id)
            continue
        if texto == "/hilo":
            ui.aviso(f"thread_id actual: {thread_id}")
            continue
        if texto == "/ayuda":
            ui.console.print(
                "[dim]/plan <tarea> descompone una tarea de varios pasos · "
                "/nueva abre otra conversacion · /hilo muestra el thread_id · /salir termina[/dim]"
            )
            continue

        turno += 1
        run_config = {
            "configurable": {"thread_id": thread_id},
            "run_name": f"chat:{settings.caso_negocio}:turno-{turno}",
            "tags": [settings.caso_negocio, f"grupo-{settings.grupo}"],
            "metadata": {"caso": settings.caso_negocio, "grupo": settings.grupo, "turno": turno, "thread_id": thread_id},
        }

        try:
            async for update in graph.astream(
                {"messages": [HumanMessage(content=texto)]}, config=run_config, stream_mode="updates"
            ):
                for salida_nodo in update.values():
                    if not salida_nodo:
                        continue
                    for mensaje in salida_nodo.get("messages", []):
                        if isinstance(mensaje, AIMessage) and mensaje.tool_calls:
                            for llamada in mensaje.tool_calls:
                                ui.tool_llamada(llamada["name"], llamada["args"])
                        elif isinstance(mensaje, ToolMessage):
                            dato = _contenido_tool(mensaje)
                            if mensaje.name == "priorizar_casos_pendientes" and "texto_para_usuario" in dato:
                                ui.priorizacion(dato["texto_para_usuario"], dato.get("fuente", ""))
                            else:
                                ui.tool_resultado(mensaje.name, str(mensaje.content))
                        elif isinstance(mensaje, AIMessage) and mensaje.content:
                            ui.respuesta_agente(mensaje.content)
                        elif isinstance(mensaje, AIMessage):
                            ui.aviso(
                                "El modelo devolvio una respuesta vacia y no invoco ninguna "
                                "herramienta. Reformule la pregunta, o use /nueva para "
                                "reiniciar la conversacion si el historial ya es muy largo."
                            )
        except Exception as exc:  # noqa: BLE001 — el REPL no debe morir por un turno fallido
            ui.error(f"Fallo al invocar el agente: {exc}")
            ui.aviso(
                f"Verifique que Ollama esta corriendo ({settings.ollama_base_url}) y que el "
                f"modelo esta descargado: ollama pull {settings.ollama_model}"
            )

        await _intervencion_humana(session)

    ui.console.print("[dim]Hasta pronto.[/dim]")


if __name__ == "__main__":
    cli()