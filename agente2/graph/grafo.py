"""Grafo de Reflexion del agente 2: puntuar, redactar, criticar."""

from typing import Literal

from langgraph.graph import END, StateGraph

from agente2.graph.criticar import aprueba, criticar_resumen
from agente2.graph.puntuar import puntuar_lote
from agente2.graph.redactar import redactar_resumen
from agente2.graph.state import ReflexionState


def nodo_puntuar(estado: ReflexionState) -> dict:
    puntuados = puntuar_lote(estado["casos"], estado["fecha_referencia"])
    return {"casos_puntuados": puntuados}


def nodo_redactar(estado: ReflexionState) -> dict:
    critica_previa = estado.get("critica") if estado.get("ciclo", 0) > 0 else None
    resumen = redactar_resumen(estado["casos_puntuados"], critica_previa=critica_previa)
    return {"resumen": resumen, "ciclo": estado.get("ciclo", 0) + 1}


def nodo_criticar(estado: ReflexionState) -> dict:
    critica = criticar_resumen(estado["resumen"], estado["casos_puntuados"])
    return {"critica": critica}


def _justificacion(c: dict) -> str:
    """Justificacion determinista, sin LLM, a partir de los datos de puntuar."""
    dias = c["dias_restantes"]
    if dias < 0:
        plazo = f"Plazo vencido hace {-dias} dias, urgencia maxima"
    elif dias >= 30:
        plazo = f"Plazo a {dias} dias, la urgencia es 0"
    else:
        plazo = f"Plazo a {dias} dias"
    partes = [f"{plazo}. Peso del tipo {c['tipo']}: {c['peso_tipo']:.2f}."]
    n = c["precedentes_negativos"]
    if c["ajuste"] > 0:
        partes.append(
            f"El historico registra {n} casos similares del mismo tipo que terminaron "
            f"en 'perdido_por_plazo' o 'rechazado', por eso suma un ajuste de +{c['ajuste']}."
        )
    elif n > 0:
        partes.append(f"Hay {n} precedente desfavorable, por debajo del umbral de ajuste.")
    else:
        partes.append("Sin precedentes desfavorables en el historico.")
    return " ".join(partes)


def _orden_prioridad(casos_puntuados: list[dict]) -> list[dict]:
    return [
        {
            "caso_id": c["caso_id"],
            "score_base": c["score_base"],
            "ajuste": c["ajuste"],
            "score": c["score"],
            "justificacion": _justificacion(c),
        }
        for c in casos_puntuados
    ]


def nodo_aceptar(estado: ReflexionState) -> dict:
    """Terminacion semantica: la critica supero el umbral."""
    return {
        "resultado": {
            "estado": "completed",
            "validado": True,
            "orden_prioridad": _orden_prioridad(estado["casos_puntuados"]),
            "resumen": estado["resumen"],
            "motivo_rechazo": None,
        }
    }


def nodo_declarar_insuficiencia(estado: ReflexionState) -> dict:
    """Se agoto max_ciclos: entrega el mejor resumen marcado como no validado.

    Divergencia con la semana 7: 'completed' y no 'failed', porque el orden
    y los scores son correctos; lo que no paso fue la redaccion."""
    critica = estado.get("critica", {})
    return {
        "resultado": {
            "estado": "completed",
            "validado": False,
            "orden_prioridad": _orden_prioridad(estado["casos_puntuados"]),
            "resumen": estado["resumen"],
            "motivo_rechazo": (
                f"El resumen no supero la revision tras {estado['ciclo']} ciclos. "
                f"Ultimo diagnostico: {critica.get('diagnostico', 'sin diagnostico')}"
            ),
        }
    }


def enrutar_despues_de_criticar(estado: ReflexionState) -> Literal["aceptar", "redactar", "insuficiente"]:
    if aprueba(estado["critica"]):
        return "aceptar"
    if estado.get("ciclo", 0) >= estado.get("max_ciclos", 2):
        return "insuficiente"
    return "redactar"


def build_reflexion_graph():
    grafo = StateGraph(ReflexionState)

    grafo.add_node("puntuar", nodo_puntuar)
    grafo.add_node("redactar", nodo_redactar)
    grafo.add_node("criticar", nodo_criticar)
    grafo.add_node("aceptar", nodo_aceptar)
    grafo.add_node("insuficiente", nodo_declarar_insuficiencia)

    grafo.set_entry_point("puntuar")
    grafo.add_edge("puntuar", "redactar")
    grafo.add_edge("redactar", "criticar")
    grafo.add_conditional_edges(
        "criticar",
        enrutar_despues_de_criticar,
        {"aceptar": "aceptar", "redactar": "redactar", "insuficiente": "insuficiente"},
    )
    grafo.add_edge("aceptar", END)
    grafo.add_edge("insuficiente", END)

    return grafo.compile()
