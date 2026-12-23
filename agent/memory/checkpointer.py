"""Memoria de corto plazo en SQLite (semana 4).

Conexion manual con check_same_thread=False: from_conn_string devuelve un
context manager y LangGraph usa varios hilos."""
import sqlite3
from pathlib import Path
from langgraph.checkpoint.sqlite import SqliteSaver

DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "checkpoints.sqlite"

def build_checkpointer(backend: str = "sqlite"):
    """Retorna un BaseCheckpointSaver según el backend: memory | sqlite | postgres."""
    if backend != "sqlite":
        raise ValueError(f"Backend de checkpointer no soportado: {backend!r}")

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    checkpointer = SqliteSaver(conn)
    checkpointer.setup()
    return checkpointer

