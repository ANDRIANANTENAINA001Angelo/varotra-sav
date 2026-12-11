"""Orchestrateur : routeur → agent (boucle de tool calling) → validation → logs.

Connexions MCP :
- store (stdio) : sous-processus lancé au démarrage et gardé ouvert ;
- services (Streamable HTTP) : une connexion courte par appel. Simple et robuste : si le serveur
  redémarre, l'appel suivant fonctionne sans logique de reconnexion ; s'il est arrêté, l'appel
  échoue proprement et l'agent l'explique au client.

Dispatcher (pour chaque tool call du LLM) :
(1) tool connu ? (2) catégorie autorisée par le routeur ? (3) arguments valides ?
(4) injection de customer_id depuis la session (5) action → mise en attente + confirmation
(6) exécution avec timeout, 1 nouvel essai pour les lectures (7) sanitize + encapsulation
(8) log (9) résultat renvoyé au LLM (avec indicateur d'erreur).

Progression : si un callback `progress` est fourni, chaque étape (routage, outil appelé,
rédaction) lui est envoyée sous forme de dictionnaire ; l'API la relaie à la page de chat.
"""

import asyncio
import json
import re
import sys
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from agent.config import AGENT_MODEL, MAX_STEPS, MAX_TOOL_OUTPUT_CHARS, ROOT_DIR, SERVICES_URL, TOOL_TIMEOUT_SECONDS
from agent.llm import complete
from agent.prompts import AGENT_PROMPT, MAX_STEPS_MESSAGE, OUT_OF_SCOPE_MESSAGE, UNAVAILABLE_NOTE
from agent.rag.retrieve import search_policies
from agent.registry import ToolInfo, build_registry, tools_for_categories, validate_arguments
from agent.router import RouteDecision, route_question
from agent.security import sanitize
from agent.session import Session
from agent.tracing import log_event, logger

YES_PATTERN = re.compile(r"^\s*(oui|yes|ok|okay|d'accord|daccord|je confirme|confirme|confirmé|vas-y|go)\b", re.IGNORECASE)
NO_PATTERN = re.compile(r"^\s*(non|no|annule|annuler|stop|pas maintenant)\b", re.IGNORECASE)
ORDER_ID_PATTERN = re.compile(r"\bVM-\d{4}\b", re.IGNORECASE)
TECHNICAL_ERROR_MESSAGE = "Désolé, une erreur technique m'empêche de répondre pour le moment. Merci de réessayer."

Progress = Callable[[dict[str, Any]], Awaitable[None]]


def describe_tool_call(name: str, arguments: dict[str, Any]) -> str:
    """Libellé compréhensible par le client de ce que fait l'agent (affiché pendant l'attente)."""
    original = name.split("__")[-1]
    order = arguments.get("order_id", "")
    if original == "search_policies":
        query = str(arguments.get("query", ""))[:80]
        return f"Consultation des politiques : « {query} »"
    if original == "convert_currency":
        return (f"Conversion de {arguments.get('amount')} {arguments.get('from_currency')} "
                f"en {arguments.get('to_currency')}")
    labels = {
        "get_order": f"Lecture de la commande {order}",
        "get_shipment_status": f"Suivi de la livraison de {order}",
        "list_customer_orders": "Recherche de vos commandes",
        "get_claim_status": f"Consultation de la réclamation {arguments.get('claim_id', '')}",
        "create_claim": f"Enregistrement de la réclamation sur {order}",
        "compute_refund": "Calcul du remboursement",
    }
    return labels.get(original, "Consultation d'un service")


@dataclass
class Turn:
    """Ce qui se passe pendant le traitement d'une question (pour la réponse et les logs)."""

    tools_called: list[str] = field(default_factory=list)
    categories_used: set[str] = field(default_factory=set)
    sources: list[str] = field(default_factory=list)
    cache: dict[str, str] = field(default_factory=dict)  # déduplication des appels identiques
    pending_created: bool = False
    progress: Progress | None = None

    async def notify(self, event: dict[str, Any]) -> None:
        """Envoie une étape au callback de progression (jamais bloquant pour la réponse)."""
        if self.progress is None:
            return
        try:
            await self.progress(event)
        except Exception:  # un affichage raté ne doit pas faire échouer la réponse
            logger.warning("Callback de progression en échec", exc_info=True)


class Assistant:
    """Assistant SAV : garde les connexions MCP et le registre des tools.

    Une classe est justifiée ici : il faut conserver un état (connexions ouvertes, registre)
    entre les questions, et le fermer proprement à l'arrêt.
    """

    def __init__(self) -> None:
        self.exit_stack = AsyncExitStack()
        self.store: Client | None = None
        self.mcp_tools: dict[str, list[Any]] = {}
        self.registry: dict[str, ToolInfo] = build_registry({})

    # ------------------------------------------------------------------ connexions
    async def start(self) -> None:
        """Lance le serveur store (stdio) et récupère la liste des tools des 2 serveurs."""
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "mcp_servers.store.server"], cwd=str(ROOT_DIR)
        )
        self.store = await self.exit_stack.enter_async_context(Client(params))
        self.mcp_tools["store"] = (await self.store.list_tools()).tools
        await self.refresh_services_tools()

    async def refresh_services_tools(self) -> bool:
        """(Re)lit les tools du serveur services ; renvoie False s'il est injoignable."""
        try:
            async with Client(SERVICES_URL) as client:
                self.mcp_tools["services"] = (await client.list_tools()).tools
        except Exception as error:  # serveur arrêté : on continue sans ses tools
            logger.warning("Serveur services injoignable (%s) : ses tools seront indisponibles.", type(error).__name__)
            log_event("erreur", source="services", detail=f"connexion impossible : {type(error).__name__}")
            return False
        finally:
            self.registry = build_registry(self.mcp_tools)
        return True

    async def close(self) -> None:
        """Ferme les connexions MCP (arrête le sous-processus store)."""
        await self.exit_stack.aclose()

    # ------------------------------------------------------------------ question
    async def ask(self, session: Session, question: str, progress: Progress | None = None) -> dict[str, Any]:
        """Traite une question et renvoie la réponse avec la trace (route, tools, sources).

        progress : callback optionnel appelé à chaque étape (routage, outil, rédaction).
        """
        started = time.perf_counter()
        log_event("question", session.session_id, customer_id=session.customer_id, question=question)
        try:
            result = await self._handle(session, question, progress)
        except Exception as error:  # filet de sécurité : l'agent ne plante jamais
            logger.exception("Erreur inattendue")
            log_event("erreur", session.session_id, detail=f"{type(error).__name__}: {error}")
            result = {"answer": TECHNICAL_ERROR_MESSAGE, "route": "ERREUR", "categories": [], "tools_called": [],
                      "sources": [], "route_reason": ""}
        result["duration_ms"] = round((time.perf_counter() - started) * 1000)
        result["pending_action"] = session.pending_action["summary"] if session.pending_action else None
        session.add_exchange(question, result["answer"])
        log_event("reponse", session.session_id, duration_ms=result["duration_ms"], answer=result["answer"],
                  route=result["route"], tools=result["tools_called"])
        return result

    async def _handle(self, session: Session, question: str, progress: Progress | None = None) -> dict[str, Any]:
        """Logique principale : confirmation en attente, routage, puis agent."""
        turn = Turn(progress=progress)
        # Une action attend la confirmation du client : « oui » l'exécute, « non » l'annule
        if session.pending_action:
            if YES_PATTERN.match(question):
                return await self._execute_pending(session, turn)
            session.pending_action = None
            if NO_PATTERN.match(question):
                log_event("action_annulee", session.session_id)
                return self._result("Très bien, l'action a été annulée. Puis-je vous aider pour autre chose ?",
                                    RouteDecision(route="CONFIRMATION"), turn)

        await turn.notify({"type": "etape", "label": "Analyse de votre question"})
        decision = await route_question(question, session.history)
        await turn.notify({"type": "route", "route": decision.route, "categories": decision.categories,
                           "reason": decision.reason})
        log_event("route_predite", session.session_id, route=decision.route, categories=decision.categories,
                  order_id=decision.order_id, reason=decision.reason, fallback=decision.fallback)
        if decision.route == "HORS_SUJET":
            return self._result(OUT_OF_SCOPE_MESSAGE, decision, turn)
        if decision.route == "CLARIFICATION":
            clarification = decision.clarification_question or "Pouvez-vous préciser votre demande (numéro de commande VM-XXXX) ?"
            return self._result(clarification, decision, turn)

        if "services" in decision.categories and "services" not in self.mcp_tools:
            await self.refresh_services_tools()  # le serveur a peut-être redémarré
        answer = await self._agent_loop(session, question, decision, turn)
        answer = await self._validate_answer(session, answer)
        log_event("route_reelle", session.session_id, predicted=decision.route,
                  categories_predites=decision.categories, categories_reelles=sorted(turn.categories_used))
        return self._result(answer, decision, turn)

    async def _agent_loop(self, session: Session, question: str, decision: RouteDecision, turn: Turn) -> str:
        """Boucle de tool calling, bornée par MAX_STEPS."""
        system_prompt = AGENT_PROMPT.format(customer_id=session.customer_id, today=date.today().isoformat())
        # Catégorie demandée par le routeur mais sans outil disponible (serveur arrêté) → on le dit à l'agent
        available = {info.category for info in self.registry.values()}
        unavailable = [category for category in decision.categories if category not in available]
        if unavailable:
            system_prompt += UNAVAILABLE_NOTE.format(categories=", ".join(unavailable))
            log_event("erreur", session.session_id, detail=f"catégories indisponibles : {unavailable}")
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            *session.history,
            {"role": "user", "content": question},
        ]
        tools = tools_for_categories(self.registry, decision.categories)
        for step in range(MAX_STEPS):
            label = "Analyse des résultats" if step else "Choix des informations à consulter"
            await turn.notify({"type": "etape", "label": label})
            message = await complete(AGENT_MODEL, messages, tools=tools or None)
            if not message.tool_calls:
                return message.content or ""
            messages.append({
                "role": "assistant",
                "content": message.content,
                "tool_calls": [
                    {"id": call.id, "type": "function",
                     "function": {"name": call.function.name, "arguments": call.function.arguments}}
                    for call in message.tool_calls
                ],
            })
            for call in message.tool_calls:
                content = await self._dispatch(session, decision, call.function.name, call.function.arguments, turn)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
            if turn.pending_created:
                return self._confirmation_message(session.pending_action or {})
        log_event("erreur", session.session_id, detail=f"MAX_STEPS ({MAX_STEPS}) atteint")
        return MAX_STEPS_MESSAGE

    # ------------------------------------------------------------------ dispatcher
    async def _dispatch(self, session: Session, decision: RouteDecision, name: str, raw_arguments: str,
                        turn: Turn) -> str:
        """Contrôle puis exécute un tool call ; renvoie le texte à donner au LLM."""
        # (1) tool connu ?
        info = self.registry.get(name)
        if info is None:
            return self._tool_error(session, name, f"outil inconnu : {name}")
        # (2) catégorie autorisée par le routeur ?
        if info.category not in decision.categories:
            return self._tool_error(session, name, f"outil non autorisé pour cette question (catégorie {info.category})")
        # (3) validation des arguments
        try:
            arguments = json.loads(raw_arguments or "{}")
        except json.JSONDecodeError:
            return self._tool_error(session, name, "arguments JSON invalides")
        problem = validate_arguments(info, arguments)
        if problem:
            return self._tool_error(session, name, problem)
        # (4) customer_id imposé par la session, jamais par le LLM
        if info.needs_customer_id:
            arguments["customer_id"] = session.customer_id
        # Déduplication : même tool + mêmes arguments → résultat déjà obtenu
        cache_key = f"{name}:{json.dumps(arguments, sort_keys=True)}"
        if cache_key in turn.cache:
            return turn.cache[cache_key] + "\n(Résultat déjà obtenu : inutile de rappeler cet outil.)"
        # (5) action → mise en attente, le client doit confirmer
        if info.kind == "action":
            session.pending_action = {"tool": name, "arguments": arguments, "summary": self._describe_action(name, arguments)}
            turn.pending_created = True
            log_event("action_en_attente", session.session_id, tool=name, arguments=arguments)
            return json.dumps({"statut": "en_attente_de_confirmation_du_client"})
        # (6) à (9)
        content = await self._execute(session, info, arguments, turn)
        turn.cache[cache_key] = content
        return content

    async def _execute(self, session: Session, info: ToolInfo, arguments: dict[str, Any], turn: Turn) -> str:
        """Exécute un tool avec timeout (+1 essai pour les lectures), puis sanitize et log."""
        log_event("tool_call", session.session_id, tool=info.name, arguments=arguments)
        await turn.notify({"type": "outil", "tool": info.name, "category": info.category,
                           "label": describe_tool_call(info.name, arguments)})
        turn.tools_called.append(info.name)
        turn.categories_used.add(info.category)
        attempts = 2 if info.kind == "read" else 1
        started = time.perf_counter()
        text, is_error = "", True
        for attempt in range(attempts):
            try:
                text, is_error = await asyncio.wait_for(self._call(info, arguments, turn), TOOL_TIMEOUT_SECONDS)
                break
            except TimeoutError:
                text = f"délai dépassé ({TOOL_TIMEOUT_SECONDS:.0f} s)"
            except Exception as error:
                text = f"service indisponible ({type(error).__name__})"
            logger.warning("Échec de %s (essai %d/%d) : %s", info.name, attempt + 1, attempts, text)
        duration = (time.perf_counter() - started) * 1000
        wrapped, matches = sanitize(text, info.name, MAX_TOOL_OUTPUT_CHARS)
        if matches:
            log_event("injection_suspectee", session.session_id, source=info.name, motifs=matches)
        log_event("tool_result", session.session_id, duration_ms=duration, tool=info.name, is_error=is_error,
                  result=text[:500])
        return json.dumps({"is_error": is_error, "resultat": wrapped}, ensure_ascii=False)

    async def _call(self, info: ToolInfo, arguments: dict[str, Any], turn: Turn) -> tuple[str, bool]:
        """Appel effectif : tool local, serveur store (stdio) ou serveur services (HTTP)."""
        if info.server == "local":
            result = await asyncio.to_thread(search_policies, arguments["query"])
            for hit in result["resultats"]:
                where = f"p. {hit['page']}" if hit["page"] else hit["section"]
                label = f"{hit['source']} — {where}" if where else hit["source"]
                if label not in turn.sources:
                    turn.sources.append(label)
            return json.dumps(result, ensure_ascii=False), False
        if info.server == "store":
            if self.store is None:
                raise RuntimeError("serveur store non démarré")
            result = await self.store.call_tool(info.original_name, arguments)
        else:
            async with Client(SERVICES_URL) as client:
                result = await client.call_tool(info.original_name, arguments)
        text = "\n".join(getattr(item, "text", "") for item in result.content)
        return text, bool(result.is_error)

    def _tool_error(self, session: Session, name: str, message: str) -> str:
        """Erreur renvoyée au LLM (il pourra corriger son appel ou expliquer le problème)."""
        log_event("erreur", session.session_id, tool=name, detail=message)
        return json.dumps({"is_error": True, "resultat": message}, ensure_ascii=False)

    # ------------------------------------------------------------------ confirmation des actions
    @staticmethod
    def _describe_action(name: str, arguments: dict[str, Any]) -> str:
        """Résumé lisible de l'action en attente."""
        if name == "store__create_claim":
            return (f"ouvrir une réclamation sur la commande {arguments.get('order_id')} "
                    f"(motif : {arguments.get('reason')}) — « {arguments.get('description')} »")
        return f"exécuter {name} avec {json.dumps(arguments, ensure_ascii=False)}"

    @staticmethod
    def _confirmation_message(pending: dict[str, Any]) -> str:
        """Question de confirmation posée au client (texte fixe, pas généré par le LLM)."""
        return f"Je vais {pending.get('summary', 'effectuer cette action')}.\nConfirmez-vous ? (oui / non)"

    async def _execute_pending(self, session: Session, turn: Turn) -> dict[str, Any]:
        """Le client a confirmé : l'orchestrateur exécute l'action directement (sans repasser par le LLM)."""
        pending = session.pending_action or {}
        session.pending_action = None
        info = self.registry[pending["tool"]]
        log_event("action_confirmee", session.session_id, tool=info.name)
        raw = json.loads(await self._execute(session, info, pending["arguments"], turn))
        if raw["is_error"]:
            answer = "L'action n'a pas pu être effectuée : " + re.sub(r"<[^>]+>", "", raw["resultat"]).strip()
        else:
            answer = "C'est fait."
            claim_match = re.search(r'"id":\s*"(RC-\d+)"', raw["resultat"])
            if claim_match:
                answer = (f"Votre réclamation {claim_match.group(1)} a bien été ouverte (statut : ouverte). "
                          "Vous recevrez une première réponse sous 48 heures ouvrées.")
        return self._result(answer, RouteDecision(route="CONFIRMATION", categories=[info.category]), turn)

    # ------------------------------------------------------------------ validation
    async def _validate_answer(self, session: Session, answer: str) -> str:
        """Vérifie que les numéros de commande cités appartiennent bien au client de la session."""
        cited = {order_id.upper() for order_id in ORDER_ID_PATTERN.findall(answer)}
        if not cited or self.store is None:
            return answer
        try:
            result = await self.store.call_tool("list_customer_orders", {"customer_id": session.customer_id})
            own = {order["id"] for order in json.loads(result.content[0].text)["commandes"]}
        except Exception:
            return answer  # validation impossible : on ne bloque pas la réponse
        foreign = cited - own
        if foreign:
            log_event("validation_echouee", session.session_id, commandes_etrangeres=sorted(foreign))
            return ("Je ne trouve pas cette commande parmi les vôtres. "
                    "Vérifiez le numéro (format VM-XXXX) ou demandez-moi la liste de vos commandes.")
        return answer

    @staticmethod
    def _result(answer: str, decision: RouteDecision, turn: Turn) -> dict[str, Any]:
        """Réponse structurée renvoyée à la CLI / à l'API."""
        return {
            "answer": answer,
            "route": decision.route,
            "categories": decision.categories,
            "route_reason": decision.reason,
            "tools_called": turn.tools_called,
            "categories_used": sorted(turn.categories_used),
            "sources": turn.sources,
        }
