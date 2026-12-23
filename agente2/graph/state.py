"""Estado del grafo de Reflexion del Agente 2."""

from typing import TypedDict


class ReflexionState(TypedDict):
    """Estado del ciclo de Reflexion. resultado solo se llena al terminar."""

    casos: list[dict]
    fecha_referencia: str
    casos_puntuados: list[dict]
    resumen: str
    critica: dict
    ciclo: int
    max_ciclos: int
    resultado: dict
