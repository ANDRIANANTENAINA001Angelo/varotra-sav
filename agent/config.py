"""Configuration centralisée du projet, lue depuis le fichier `.env`.

Toutes les valeurs réglables passent par ici : aucune « valeur magique » ailleurs dans le code.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Racine du projet (dossier qui contient pyproject.toml)
ROOT_DIR: Path = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")


def _get_bool(name: str, default: bool) -> bool:
    """Lit une variable booléenne (« true », « 1 », « oui » → vrai)."""
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "oui", "on"}


# --- OpenAI ---
OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
ROUTER_MODEL: str = os.getenv("ROUTER_MODEL", "gpt-4.1-mini")
AGENT_MODEL: str = os.getenv("AGENT_MODEL", "gpt-5.4-nano")
# Effort de raisonnement des modèles GPT-5 ; l'API Chat Completions n'accepte que « none » avec des tools
REASONING_EFFORT: str = os.getenv("REASONING_EFFORT", "none")
LLM_TIMEOUT_SECONDS: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "60"))

# --- Chemins ---
CORPUS_DIR: Path = ROOT_DIR / os.getenv("CORPUS_DIR", "data/corpus")
DB_PATH: Path = ROOT_DIR / os.getenv("DB_PATH", "data/db/varotra.db")
CHROMA_DIR: Path = ROOT_DIR / os.getenv("CHROMA_DIR", "data/chroma")
UPLOADS_DIR: Path = ROOT_DIR / os.getenv("UPLOADS_DIR", "data/uploads")  # documents ajoutés via /admin
# doc_id des documents du corpus retirés via /admin : ignorés par les ingestions suivantes (make ingest, deploy.sh)
EXCLUSIONS_PATH: Path = CHROMA_DIR / "exclusions.json"
LOGS_DIR: Path = ROOT_DIR / os.getenv("LOGS_DIR", "logs")

# --- RAG ---
EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "intfloat/multilingual-e5-small")
CHROMA_COLLECTION: str = os.getenv("CHROMA_COLLECTION", "politiques_sav")
CHUNK_MAX_TOKENS: int = int(os.getenv("CHUNK_MAX_TOKENS", "300"))
RETRIEVAL_TOP_K: int = int(os.getenv("RETRIEVAL_TOP_K", "5"))
SIMILARITY_THRESHOLD: float = float(os.getenv("SIMILARITY_THRESHOLD", "0.84"))

# --- Serveurs MCP ---
SERVICES_HOST: str = os.getenv("SERVICES_HOST", "127.0.0.1")
SERVICES_PORT: int = int(os.getenv("SERVICES_PORT", "8001"))
SERVICES_URL: str = os.getenv("SERVICES_URL", f"http://{SERVICES_HOST}:{SERVICES_PORT}/mcp")
FRANKFURTER_URL: str = os.getenv("FRANKFURTER_URL", "https://api.frankfurter.dev/v2/rate")
HTTP_TIMEOUT_SECONDS: float = float(os.getenv("HTTP_TIMEOUT_SECONDS", "5"))

# --- Agent ---
MAX_STEPS: int = int(os.getenv("MAX_STEPS", "6"))
TOOL_TIMEOUT_SECONDS: float = float(os.getenv("TOOL_TIMEOUT_SECONDS", "15"))
MAX_TOOL_OUTPUT_CHARS: int = int(os.getenv("MAX_TOOL_OUTPUT_CHARS", "8000"))
HISTORY_MAX_MESSAGES: int = int(os.getenv("HISTORY_MAX_MESSAGES", "12"))

# --- API web et protections de la démo publique ---
API_HOST: str = os.getenv("API_HOST", "127.0.0.1")
API_PORT: int = int(os.getenv("API_PORT", "8000"))
ADMIN_TOKEN: str = os.getenv("ADMIN_TOKEN", "")
PUBLIC_DEMO_ENABLED: bool = _get_bool("PUBLIC_DEMO_ENABLED", True)
RATE_LIMIT_PER_MINUTE: int = int(os.getenv("RATE_LIMIT_PER_MINUTE", "10"))
DAILY_CHAT_LIMIT: int = int(os.getenv("DAILY_CHAT_LIMIT", "300"))
MAX_QUESTION_CHARS: int = int(os.getenv("MAX_QUESTION_CHARS", "1000"))
MAX_UPLOAD_BYTES: int = int(os.getenv("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))
ALLOWED_UPLOAD_EXTENSIONS: tuple[str, ...] = (".pdf", ".md", ".txt")
