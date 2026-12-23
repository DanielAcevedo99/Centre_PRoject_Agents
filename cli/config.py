"""Configuracion leida de variables de entorno. Los defaults son los del CI."""

import os
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    ollama_model: str
    ollama_base_url: str
    ollama_num_ctx: int
    api_base_url: str
    agente2_url: str
    agente2_timeout: float
    caso_negocio: str
    grupo: str
    langsmith_tracing: bool
    langsmith_project: str
    # RAG del curso
    rag_base_url: str
    rag_email: str
    rag_password: str
    rag_collection: str


@lru_cache
def get_settings() -> Settings:
    return Settings(
        ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5:3b"),
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        # Sin num_ctx, Ollama trunca el prompt y devuelve respuestas vacias.
        ollama_num_ctx=int(os.getenv("OLLAMA_NUM_CTX", "8192")),
        api_base_url=os.getenv("API_BASE_URL", "http://localhost:8080"),
        # En el compose es el nombre del servicio, no localhost.
        agente2_url=os.getenv("AGENTE2_URL", "http://localhost:8001"),
        agente2_timeout=float(os.getenv("AGENTE2_TIMEOUT", "45")),
        caso_negocio=os.getenv("CASO_NEGOCIO", "centro_proyectos"),
        grupo=os.getenv("GRUPO", "00"),
        langsmith_tracing=os.getenv("LANGCHAIN_TRACING_V2", "false").lower() == "true",
        langsmith_project=os.getenv("LANGCHAIN_PROJECT", ""),
        rag_base_url=os.getenv("RAG_BASE_URL", ""),
        rag_email=os.getenv("RAG_EMAIL", ""),
        rag_password=os.getenv("RAG_PASSWORD", ""),
        rag_collection=os.getenv("RAG_COLLECTION", ""),
    )
