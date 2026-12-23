"""Configuracion minima del Agente 2"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# En Docker no hay .env; todo llega por el compose.
load_dotenv()


@dataclass
class Settings:
    ollama_model: str
    ollama_base_url: str
    ollama_num_ctx: int
    max_ciclos_reflexion: int


def get_settings() -> Settings:
    return Settings(
        ollama_model=os.environ.get("OLLAMA_MODEL", "qwen2.5:3b"),
        ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
        # Sin num_ctx, Ollama trunca el prompt y devuelve vacio.
        ollama_num_ctx=int(os.environ.get("OLLAMA_NUM_CTX", "8192")),
        max_ciclos_reflexion=int(os.environ.get("MAX_CICLOS_REFLEXION", "2")),
    )
