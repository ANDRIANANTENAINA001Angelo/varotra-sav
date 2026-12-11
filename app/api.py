"""API web (FastAPI) : page client /chat, page admin /admin et endpoints JSON sous /api/….

Lancement : poetry run uvicorn app.api:app --host 127.0.0.1 --port 8000
Les connexions MCP sont ouvertes au démarrage (lifespan) et fermées à l'arrêt.

Protections de la démo publique (branchée sur une vraie clé OpenAI) :
- /admin et /api/admin/* protégés par ADMIN_TOKEN (authentification HTTP Basic, mot de passe = jeton) ;
- limite de requêtes par IP et par minute + plafond journalier global sur /api/chat ;
- longueur maximale des questions, taille et format des fichiers uploadés contrôlés ;
- interrupteur PUBLIC_DEMO_ENABLED pour couper le chat sans arrêter le serveur.

/api/chat/stream renvoie la même réponse que /api/chat, précédée des étapes en cours
(routage, outils appelés) au format Server-Sent Events : la page affiche ce que fait l'agent.
"""

import asyncio
import json
import re
import secrets
import time
from collections import OrderedDict, defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from agent import config
from agent.orchestrator import Assistant
from agent.prompts import DEMO_DISABLED_MESSAGE
from agent.rag import index
from agent.session import Session
from agent.tracing import log_event
from mcp_servers.store import db

STATIC_DIR: Path = Path(__file__).parent / "static"
UPLOADS_DIR: Path = config.UPLOADS_DIR
DOC_ID_PATTERN: re.Pattern[str] = re.compile(r"[0-9a-f]{16}")
MEDIA_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".md": "text/plain; charset=utf-8",  # affiché tel quel dans le navigateur, jamais interprété
    ".txt": "text/plain; charset=utf-8",
}
MAX_SESSIONS: int = 500

assistant = Assistant()
sessions: OrderedDict[str, Session] = OrderedDict()
recent_requests: dict[str, deque[float]] = defaultdict(deque)
daily_counter: dict[str, Any] = {"day": date.today(), "count": 0}
background_tasks: set[asyncio.Task[None]] = set()  # garde une référence aux réponses en cours de calcul


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Démarrage : connexions MCP + chargement du modèle d'embeddings ; arrêt : fermeture propre."""
    await assistant.start()
    await asyncio.to_thread(index.get_embedder)  # évite 5 s d'attente à la première question
    yield
    await assistant.close()


app = FastAPI(title="Varotra Mahomby — Assistant SAV", lifespan=lifespan, docs_url=None, redoc_url=None)
basic_auth = HTTPBasic(auto_error=False)


# ---------------------------------------------------------------------------- protections
def require_admin(credentials: HTTPBasicCredentials | None = Depends(basic_auth)) -> None:
    """Vérifie le jeton admin (comparaison à temps constant). Sans jeton configuré : admin fermé."""
    valid = bool(
        config.ADMIN_TOKEN
        and credentials
        and secrets.compare_digest(credentials.password.encode(), config.ADMIN_TOKEN.encode())
    )
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Jeton administrateur requis.",
            headers={"WWW-Authenticate": 'Basic realm="Administration Varotra"'},
        )


def client_ip(request: Request) -> str:
    """IP du visiteur ; derrière le reverse proxy local, on lit l'en-tête X-Real-IP posé par nginx."""
    direct = request.client.host if request.client else "inconnu"
    if direct == "127.0.0.1":
        return request.headers.get("x-real-ip", direct)
    return direct


def check_rate_limits(ip: str) -> None:
    """Limite par IP (fenêtre glissante d'une minute) et plafond global par jour (mémoire du processus)."""
    now = time.monotonic()
    window = recent_requests[ip]
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= config.RATE_LIMIT_PER_MINUTE:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            f"Trop de questions : maximum {config.RATE_LIMIT_PER_MINUTE} par minute. Patientez un instant.")
    if daily_counter["day"] != date.today():
        daily_counter.update(day=date.today(), count=0)
    if daily_counter["count"] >= config.DAILY_CHAT_LIMIT:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            "La limite quotidienne de la démo est atteinte. Revenez demain.")
    window.append(now)
    daily_counter["count"] += 1


# ---------------------------------------------------------------------------- pages
@app.get("/", include_in_schema=False)
async def home() -> RedirectResponse:
    """Redirige vers la page client."""
    return RedirectResponse("/chat")


@app.get("/chat", include_in_schema=False)
async def chat_page() -> FileResponse:
    """Page de chat client."""
    return FileResponse(STATIC_DIR / "chat.html")


@app.get("/admin", include_in_schema=False, dependencies=[Depends(require_admin)])
async def admin_page() -> FileResponse:
    """Page d'administration de la base de connaissances (protégée)."""
    return FileResponse(STATIC_DIR / "admin.html")


# ---------------------------------------------------------------------------- API publique
class ChatRequest(BaseModel):
    """Question envoyée par la page de chat."""

    customer_id: str = Field(pattern=r"^C\d{3}$")
    question: str = Field(min_length=1)
    session_id: str | None = None


@app.get("/api/health")
async def health() -> dict[str, Any]:
    """Test de santé (utilisé par deploy.sh)."""
    return {"status": "ok", "services_tools": "services" in assistant.mcp_tools, "demo": config.PUBLIC_DEMO_ENABLED}


@app.get("/api/customers")
async def customers() -> list[dict[str, str]]:
    """Clients de démonstration (simulation de l'authentification : liste déroulante)."""
    with db.connect() as connection:
        rows = connection.execute("SELECT id, name, country FROM customers ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def prepare_chat(payload: ChatRequest, request: Request) -> tuple[Session, str]:
    """Contrôles communs aux deux endpoints de chat ; renvoie la session et la question nettoyée."""
    if not config.PUBLIC_DEMO_ENABLED:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, DEMO_DISABLED_MESSAGE)
    question = payload.question.strip()
    if len(question) > config.MAX_QUESTION_CHARS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Question trop longue ({len(question)} caractères, maximum {config.MAX_QUESTION_CHARS}).")
    check_rate_limits(client_ip(request))

    session = sessions.get(payload.session_id or "")
    if session is None or session.customer_id != payload.customer_id:
        session = Session(customer_id=payload.customer_id)
        sessions[session.session_id] = session
        while len(sessions) > MAX_SESSIONS:  # borne la mémoire : on oublie les plus anciennes
            sessions.popitem(last=False)
    sessions.move_to_end(session.session_id)
    return session, question


@app.post("/api/chat")
async def chat(payload: ChatRequest, request: Request) -> dict[str, Any]:
    """Pose une question à l'assistant pour le client choisi (réponse complète en une fois)."""
    session, question = prepare_chat(payload, request)
    result = await assistant.ask(session, question)
    return {"session_id": session.session_id, **result}


def sse(event: dict[str, Any]) -> str:
    """Formate un événement Server-Sent Events."""
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@app.post("/api/chat/stream")
async def chat_stream(payload: ChatRequest, request: Request) -> StreamingResponse:
    """Comme /api/chat, mais envoie au fil de l'eau les étapes de l'agent puis la réponse finale."""
    session, question = prepare_chat(payload, request)  # erreurs (429, 422, 503) renvoyées avant le flux
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def run() -> None:
        """Calcule la réponse ; la termine même si le visiteur ferme la page (historique cohérent)."""
        progress: Callable[[dict[str, Any]], Awaitable[None]] = queue.put
        try:
            result = await assistant.ask(session, question, progress=progress)
            await queue.put({"type": "reponse", "session_id": session.session_id, **result})
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)

    async def events() -> AsyncIterator[str]:
        while (event := await queue.get()) is not None:
            yield sse(event)

    # X-Accel-Buffering : nginx transmet chaque événement immédiatement au lieu de les mettre en tampon
    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------- API admin
@app.get("/api/admin/documents", dependencies=[Depends(require_admin)])
async def list_documents() -> list[dict[str, Any]]:
    """Documents indexés."""
    return await run_in_threadpool(index.list_documents)


@app.post("/api/admin/documents", dependencies=[Depends(require_admin)])
async def upload_document(file: UploadFile) -> dict[str, Any]:
    """Ajoute un document (pdf, md, txt ; 5 Mo max) puis l'indexe à chaud."""
    filename = Path(file.filename or "").name
    safe_name = re.sub(r"[^\w.\-]", "_", filename)
    if Path(safe_name).suffix.lower() not in config.ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            f"Formats acceptés : {', '.join(config.ALLOWED_UPLOAD_EXTENSIONS)}.")
    content = await file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(content) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE,
                            f"Fichier trop volumineux (maximum {config.MAX_UPLOAD_BYTES // (1024 * 1024)} Mo).")
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    target = UPLOADS_DIR / safe_name
    target.write_bytes(content)
    try:
        report = await run_in_threadpool(index.ingest_file, target)
    except Exception as error:  # PDF illisible, encodage… → message clair, pas de plantage
        target.unlink(missing_ok=True)
        log_event("erreur", source="upload", filename=safe_name, detail=str(error))
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Document illisible : {error}") from error
    if report.get("status") in ("rejete", "deja_indexe"):
        target.unlink(missing_ok=True)  # rien de nouveau n'a été indexé : on ne garde pas le fichier
    return report


def check_doc_id(doc_id: str) -> None:
    """Refuse tout identifiant qui n'a pas la forme d'un hash (pas de chemin dans l'URL)."""
    if not DOC_ID_PATTERN.fullmatch(doc_id):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Identifiant de document invalide.")


@app.get("/api/admin/documents/{doc_id}", dependencies=[Depends(require_admin)])
async def get_document(doc_id: str) -> dict[str, Any]:
    """Passages indexés d'un document (ce que l'assistant peut retrouver)."""
    check_doc_id(doc_id)
    document = await run_in_threadpool(index.get_document, doc_id)
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document introuvable.")
    return document


@app.get("/api/admin/documents/{doc_id}/file", dependencies=[Depends(require_admin)])
async def get_document_file(doc_id: str) -> FileResponse:
    """Fichier original, affiché dans le navigateur (PDF) ou en texte brut (md, txt)."""
    check_doc_id(doc_id)
    path = await run_in_threadpool(index.find_document_file, doc_id)
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Fichier original introuvable.")
    return FileResponse(path, media_type=MEDIA_TYPES[path.suffix.lower()], filename=path.name,
                        content_disposition_type="inline")


@app.delete("/api/admin/documents/{doc_id}", dependencies=[Depends(require_admin)])
async def delete_document(doc_id: str) -> dict[str, Any]:
    """Retire un document de l'index. Fichier ajouté via /admin : supprimé du disque.
    Fichier du corpus (versionné) : conservé, mais exclu des ingestions suivantes."""
    check_doc_id(doc_id)
    path = await run_in_threadpool(index.find_document_file, doc_id)
    removed = await run_in_threadpool(index.remove_document, doc_id)
    if not removed:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document introuvable.")
    file_deleted = bool(path and path.parent == UPLOADS_DIR)
    if file_deleted and path:
        path.unlink(missing_ok=True)
    return {"doc_id": doc_id, "chunks_supprimes": removed, "fichier_supprime": file_deleted}
