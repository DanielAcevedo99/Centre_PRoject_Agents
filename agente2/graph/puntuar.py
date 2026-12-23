"""Nodo 'puntuar': score determinista de cada caso."""

import sqlite3
from datetime import date
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "triage.db"

AJUSTE_MAXIMO = 2.0
UMBRAL_PRECEDENTES_NEGATIVOS = 2

# Palabras frecuentes que no sirven como clave de busqueda.
PALABRAS_VACIAS = {
    "convocatoria", "convocatorias", "entidad", "proyecto", "proyectos",
    "politica", "politicas", "institucional", "universidad", "centro",
    "miembro", "miembros", "equipo", "sobre", "segun", "desde", "hasta",
    "porque", "cuando", "donde", "tiene", "tienen",
}
MAX_PALABRAS_CLAVE = 5  # acota consultas: el motivo es entrada no confiable


def _dias_restantes(plazo: str, fecha_referencia: str) -> int:
    """Dias entre fecha_referencia y plazo; puede ser negativo."""
    d_plazo = date.fromisoformat(plazo)
    d_ref = date.fromisoformat(fecha_referencia)
    return (d_plazo - d_ref).days


def _clamp(valor: float, minimo: float, maximo: float) -> float:
    return max(minimo, min(maximo, valor))


def _pesos_vigentes(conn: sqlite3.Connection, fecha_referencia: str) -> dict[str, float]:
    """Peso de la fila mas reciente vigente a fecha_referencia (Entrega 6)."""
    filas = conn.execute(
        """
        SELECT c.criterio, c.peso
        FROM criterios_priorizacion c
        WHERE c.vigente_desde = (
            SELECT MAX(c2.vigente_desde)
            FROM criterios_priorizacion c2
            WHERE c2.criterio = c.criterio
              AND c2.vigente_desde <= ?
        )
        """,
        (fecha_referencia,),
    ).fetchall()
    return {criterio: peso for criterio, peso in filas}


def _palabras_clave(motivo: str) -> list[str]:
    """Palabras clave alfanumericas: '%' y '_' son comodines de LIKE."""
    claves: list[str] = []
    for bruta in motivo.split():
        p = bruta.strip(".,;:()\"'").lower()
        if len(p) <= 4 or not p.isalnum() or p in PALABRAS_VACIAS or p in claves:
            continue
        claves.append(p)
        if len(claves) == MAX_PALABRAS_CLAVE:
            break
    return claves


def _precedentes_negativos(conn: sqlite3.Connection, tipo: str, motivo: str) -> int:
    """Maximo (no suma) de precedentes desfavorables por palabra clave."""
    maximo = 0
    for clave in _palabras_clave(motivo):
        fila = conn.execute(
            """
            SELECT COUNT(*) FROM casos_historicos
            WHERE tipo = ?
              AND motivo LIKE ?
              AND resultado IN ('perdido_por_plazo', 'rechazado')
            """,
            (tipo, f"%{clave}%"),
        ).fetchone()
        maximo = max(maximo, fila[0] if fila else 0)
    return maximo


def puntuar_caso(caso: dict, fecha_referencia: str, conn: sqlite3.Connection, pesos: dict[str, float]) -> dict:
    """score_base, ajuste y los datos que la justificacion necesita."""
    dias = _dias_restantes(caso["plazo"], fecha_referencia)
    urgencia = _clamp((30 - dias) / 30, 0.0, 1.0)
    peso_tipo = pesos.get(caso["tipo"], 0.0)
    peso_plazo = pesos.get("plazo_dias", 0.5)

    score_base = round(10 * (peso_plazo * urgencia + peso_tipo), 2)

    n_precedentes = _precedentes_negativos(conn, caso["tipo"], caso["motivo"])
    ajuste = AJUSTE_MAXIMO if n_precedentes >= UMBRAL_PRECEDENTES_NEGATIVOS else 0.0

    score = round(score_base + ajuste, 2)

    return {
        "caso_id": caso["caso_id"],
        "tipo": caso["tipo"],
        "convocatoria_id": caso["convocatoria_id"],
        "dias_restantes": dias,
        "peso_tipo": peso_tipo,
        "score_base": score_base,
        "ajuste": ajuste,
        "score": score,
        "precedentes_negativos": n_precedentes,
    }


def puntuar_lote(casos: list[dict], fecha_referencia: str) -> list[dict]:
    """Puntua el lote y lo devuelve ordenado de mayor a menor score."""
    conn = sqlite3.connect(str(DB_PATH))
    try:
        pesos = _pesos_vigentes(conn, fecha_referencia)
        resultados = [puntuar_caso(c, fecha_referencia, conn, pesos) for c in casos]
    finally:
        conn.close()
    return sorted(resultados, key=lambda r: r["score"], reverse=True)
