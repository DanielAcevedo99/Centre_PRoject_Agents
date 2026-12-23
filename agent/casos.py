"""Tabla casos_escalados, propiedad del agente 1.

Solo se escribe tras la confirmacion de un directivo. La semilla usa plazos
relativos a hoy para que los scores sean siempre 8.83, 5.33 y 2.0."""

import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "casos_escalados.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS casos_escalados (
    caso_id          VARCHAR(10) PRIMARY KEY,
    tipo             VARCHAR(30) NOT NULL,   -- brecha_perfil | brecha_financiera | riesgo_reputacional
    convocatoria_id  VARCHAR(20) NOT NULL,
    plazo            DATE NOT NULL,
    motivo           TEXT NOT NULL,
    escalado_por     VARCHAR(20) NOT NULL,   -- cedula: NUNCA sale del agente 1
    estado           VARCHAR(12) NOT NULL DEFAULT 'pendiente',  -- pendiente | revisado
    fecha_escalado   DATE NOT NULL,
    revisado_por     VARCHAR(20),
    fecha_revision   TIMESTAMP
);
"""

# (caso_id, tipo, convocatoria_id, dias_hasta_plazo, motivo, escalado_por, estado)
SEMILLA = [
    ("ESC-013", "brecha_perfil", "CONV-003", 10,
     "Falta experiencia certificada en evaluacion de impacto", "1020340003", "revisado"),
    ("ESC-014", "riesgo_reputacional", "CONV-021", 16,
     "Entidad convocante del sector extractivo", "1020340003", "pendiente"),
    ("ESC-015", "brecha_financiera", "CONV-006", 4,
     "La convocatoria reconoce overhead maximo del 12% y la politica institucional fija un minimo del 15%",
     "1020340005", "pendiente"),
    ("ESC-016", "brecha_perfil", "CONV-009", 31,
     "Ningun miembro con nivel senior disponible", "1020340003", "pendiente"),
]


def _conectar() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def sembrar(reset: bool = False) -> int:
    """Crea y siembra la tabla. Sin reset solo siembra si esta vacia."""
    conn = _conectar()
    try:
        conn.executescript(SCHEMA)
        if reset:
            conn.execute("DELETE FROM casos_escalados")
        elif conn.execute("SELECT COUNT(*) FROM casos_escalados").fetchone()[0] > 0:
            return 0
        hoy = date.today()
        filas = [
            (cid, tipo, conv, (hoy + timedelta(days=d)).isoformat(), motivo, por, estado,
             (hoy - timedelta(days=2)).isoformat())
            for cid, tipo, conv, d, motivo, por, estado in SEMILLA
        ]
        conn.executemany(
            "INSERT INTO casos_escalados (caso_id, tipo, convocatoria_id, plazo, motivo, "
            "escalado_por, estado, fecha_escalado) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            filas,
        )
        conn.commit()
        return len(filas)
    finally:
        conn.close()


def listar_pendientes() -> list[dict]:
    """SELECT de pendientes, ordenados por plazo (que es tambien el plan B)."""
    sembrar()
    conn = _conectar()
    try:
        filas = conn.execute(
            "SELECT caso_id, tipo, convocatoria_id, plazo, motivo, escalado_por "
            "FROM casos_escalados WHERE estado = 'pendiente' ORDER BY plazo, caso_id"
        ).fetchall()
        return [dict(f) for f in filas]
    finally:
        conn.close()


def marcar_revisado(caso_id: str, revisado_por: str) -> dict:
    """Marca el caso como revisado. Solo tras confirmacion del directivo."""
    conn = _conectar()
    try:
        cur = conn.execute(
            "UPDATE casos_escalados SET estado = 'revisado', revisado_por = ?, fecha_revision = ? "
            "WHERE caso_id = ? AND estado = 'pendiente'",
            (revisado_por, datetime.now().isoformat(timespec="seconds"), caso_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            return {"error": f"{caso_id} no existe o ya estaba revisado."}
        return {"caso_id": caso_id, "estado": "revisado"}
    finally:
        conn.close()
