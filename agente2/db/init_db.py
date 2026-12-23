"""Crea y llena agente2/data/triage.db. Se corre en el build de la imagen."""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "triage.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS casos_historicos (
    id INTEGER PRIMARY KEY,
    tipo VARCHAR(30),              -- 'brecha_perfil' | 'brecha_financiera' | 'riesgo_reputacional'
    convocatoria_id VARCHAR(20),
    motivo TEXT,
    resultado VARCHAR(20),         -- 'aprobado' | 'rechazado' | 'perdido_por_plazo'
    fecha_resolucion DATE
);

CREATE TABLE IF NOT EXISTS criterios_priorizacion (
    id INTEGER PRIMARY KEY,
    criterio VARCHAR(40),          -- 'plazo_dias' | 'brecha_perfil' | 'brecha_financiera'
                                    -- | 'riesgo_reputacional' | 'precedente_negativo'
    peso DECIMAL(3,2),
    vigente_desde DATE
);
"""

# Pesos vigentes, tal como quedaron documentados en la Entrega 6.
CRITERIOS = [
    (1, "plazo_dias", 0.50, "2026-01-01"),
    (2, "riesgo_reputacional", 0.30, "2026-01-01"),
    (3, "brecha_financiera", 0.25, "2026-01-01"),
    (4, "brecha_perfil", 0.20, "2026-01-01"),
    (5, "precedente_negativo", 0.20, "2026-01-01"),
]

# Las filas 1 y 2 sustentan el ajuste de +2.0 de ESC-015.
CASOS_HISTORICOS = [
    (1, "brecha_financiera", "CONV-002", "Overhead maximo reconocido superaba la politica institucional", "perdido_por_plazo", "2026-03-15"),
    (2, "brecha_financiera", "CONV-004", "Brecha de overhead detectada tarde, plazo vencido antes de resolver", "perdido_por_plazo", "2026-05-02"),
    (3, "brecha_perfil", "CONV-011", "Ningun miembro con experiencia en consorcios internacionales", "aprobado", "2026-02-20"),
    (4, "brecha_perfil", "CONV-013", "Falta nivel senior en el area de educacion superior", "rechazado", "2026-04-10"),
    (5, "riesgo_reputacional", "CONV-017", "Entidad convocante con antecedentes de mineria a cielo abierto", "rechazado", "2026-04-28"),
    (6, "riesgo_reputacional", "CONV-019", "Convocatoria de empresa con litigios ambientales activos", "aprobado", "2026-06-05"),
    (7, "brecha_financiera", "CONV-008", "Contrapartida exigida superaba el limite institucional", "rechazado", "2026-06-18"),
    (8, "brecha_perfil", "CONV-010", "Equipo disponible cubria los requisitos con apoyo externo", "aprobado", "2026-07-01"),
]


def main() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    try:
        conn.executescript(SCHEMA)
        conn.executemany(
            "INSERT OR REPLACE INTO criterios_priorizacion (id, criterio, peso, vigente_desde) VALUES (?, ?, ?, ?)",
            CRITERIOS,
        )
        conn.executemany(
            "INSERT OR REPLACE INTO casos_historicos (id, tipo, convocatoria_id, motivo, resultado, fecha_resolucion) VALUES (?, ?, ?, ?, ?, ?)",
            CASOS_HISTORICOS,
        )
        conn.commit()
    finally:
        conn.close()
    print(f"Base de datos creada en: {DB_PATH}")
    print(f"  criterios_priorizacion: {len(CRITERIOS)} filas")
    print(f"  casos_historicos: {len(CASOS_HISTORICOS)} filas")


if __name__ == "__main__":
    main()
