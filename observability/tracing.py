"""Decorador trazable: @traceable de LangSmith solo si el tracing esta activo."""

import os
from typing import Callable


def tracing_activo() -> bool:
    return os.getenv("LANGCHAIN_TRACING_V2", "false").lower() == "true" and bool(
        os.getenv("LANGCHAIN_API_KEY")
    )


def trazable(name: str | None = None) -> Callable:
    """Aplica @traceable de LangSmith si hay tracing configurado; si no, no-op."""

    def decorator(func: Callable) -> Callable:
        if tracing_activo():
            from langsmith import traceable

            return traceable(name=name or func.__name__)(func)
        return func

    return decorator
