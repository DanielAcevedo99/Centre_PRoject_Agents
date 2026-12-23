"""Memoria de largo plazo (semana 4): InMemoryStore que escribe a disco en cada put."""

import json
from pathlib import Path

from langgraph.store.memory import InMemoryStore

DATA_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "store.json"

_singleton: "PersistentStore | None" = None


def _cargar(store: InMemoryStore) -> None:
    if not DATA_PATH.exists():
        return
    try:
        registros = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return
    for r in registros:
        InMemoryStore.put(store, tuple(r["namespace"]), r["key"], r["value"])


def _guardar(store: InMemoryStore) -> None:
    items = store.search((), limit=1000)
    registros = [
        {"namespace": list(item.namespace), "key": item.key, "value": item.value}
        for item in items
    ]
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(json.dumps(registros, ensure_ascii=False, indent=2), encoding="utf-8")


class PersistentStore(InMemoryStore):
    """InMemoryStore que persiste a disco en cada escritura (write-through)."""

    def put(self, *args, **kwargs):
        resultado = super().put(*args, **kwargs)
        try:
            _guardar(self)
        except OSError:
            pass  # No romper la conversacion por un fallo de disco.
        return resultado


def build_store() -> InMemoryStore:
    """Store de memoria de largo plazo (persiste ENTRE conversaciones)."""
    global _singleton
    if _singleton is not None:
        return _singleton

    store = PersistentStore()
    _cargar(store)
    _singleton = store
    return store