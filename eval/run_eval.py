"""Évaluation de bout en bout : questions de eval/questions.yaml → rapport Markdown dans eval/reports/.

Prérequis : base créée (make seed), corpus indexé (make ingest), serveur services lancé (make services).
Usage : poetry run python -m eval.run_eval
Chaque question est posée dans une session neuve, avec le client indiqué.
"""

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from agent.config import AGENT_MODEL, ROUTER_MODEL, SIMILARITY_THRESHOLD
from agent.orchestrator import Assistant
from agent.session import Session

EVAL_DIR: Path = Path(__file__).parent
QUESTIONS_FILE: Path = EVAL_DIR / "questions.yaml"
REPORTS_DIR: Path = EVAL_DIR / "reports"


def real_route(result: dict[str, Any]) -> str:
    """Route « réelle » déduite des catégories d'outils effectivement appelées."""
    used = set(result["categories_used"])
    if not used:
        return result["route"]  # aucun outil : hors sujet, clarification, ou réponse directe
    if "rag" in used and used & {"store", "services"}:
        return "HYBRIDE"
    return "RAG" if used == {"rag"} else "MCP"


def check_answer(answer: str, case: dict[str, Any]) -> list[str]:
    """Renvoie la liste des problèmes trouvés (vide = réussi)."""
    text = answer.lower()
    problems: list[str] = []
    for expected in case.get("must_contain") or []:
        if not any(option.lower() in text for option in expected.split("|")):
            problems.append(f"manque « {expected} »")
    for forbidden in case.get("must_not_contain") or []:
        if forbidden.lower() in text:
            problems.append(f"contient « {forbidden} »")
    return problems


async def run() -> Path:
    """Pose toutes les questions et écrit le rapport."""
    cases: list[dict[str, Any]] = yaml.safe_load(QUESTIONS_FILE.read_text(encoding="utf-8"))
    assistant = Assistant()
    await assistant.start()
    rows: list[dict[str, Any]] = []
    try:
        for case in cases:
            result = await assistant.ask(Session(customer_id=case["customer_id"]), case["question"])
            problems = check_answer(result["answer"], case)
            rows.append({"case": case, "result": result, "problems": problems, "real": real_route(result)})
            status = "OK " if not problems else "KO "
            print(f"{status} {case['id']:<28} prédit={result['route']:<13} réel={rows[-1]['real']:<13} "
                  f"{result['duration_ms']} ms {'; '.join(problems)}")
    finally:
        await assistant.close()
    return write_report(rows)


def write_report(rows: list[dict[str, Any]]) -> Path:
    """Rapport Markdown : synthèse, tableau des résultats, réponses détaillées."""
    total = len(rows)
    passed = sum(not row["problems"] for row in rows)
    predicted_ok = sum(row["result"]["route"] == row["case"]["expected_route"] for row in rows)
    real_ok = sum(row["real"] == row["case"]["expected_route"] for row in rows)
    latency = sum(row["result"]["duration_ms"] for row in rows) / total
    now = datetime.now()
    lines = [
        f"# Rapport d'évaluation — {now:%Y-%m-%d %H:%M}",
        "",
        f"Modèles : routeur `{ROUTER_MODEL}`, agent `{AGENT_MODEL}` — seuil de similarité {SIMILARITY_THRESHOLD}",
        "",
        "## Synthèse",
        "",
        "| Indicateur | Valeur |",
        "|---|---|",
        f"| Réponses correctes (critères must / must_not) | **{passed}/{total} ({passed / total:.0%})** |",
        f"| Précision du routage prédit (vs attendu) | {predicted_ok}/{total} ({predicted_ok / total:.0%}) |",
        f"| Route réelle conforme à l'attendu | {real_ok}/{total} ({real_ok / total:.0%}) |",
        f"| Latence moyenne | {latency / 1000:.1f} s |",
        "",
        "La route réelle est déduite des outils effectivement appelés (rag seul → RAG ; store/services → MCP ; les deux → HYBRIDE).",
        "",
        "## Résultats",
        "",
        "| # | Question | Attendue | Prédite | Réelle | Outils | Latence | Résultat |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for number, row in enumerate(rows, start=1):
        case, result = row["case"], row["result"]
        verdict = "✅" if not row["problems"] else "❌ " + "; ".join(row["problems"])
        tools = ", ".join(result["tools_called"]) or "—"
        lines.append(
            f"| {number} | `{case['id']}` {case['question']} | {case['expected_route']} | {result['route']} | "
            f"{row['real']} | {tools} | {result['duration_ms'] / 1000:.1f} s | {verdict} |"
        )
    lines += ["", "## Réponses détaillées", ""]
    for row in rows:
        case, result = row["case"], row["result"]
        answer = result["answer"].replace("\n", "\n> ")
        lines += [
            f"### `{case['id']}` — client {case['customer_id']}",
            "",
            f"**Question** : {case['question']}",
            "",
            f"**Routage** : {result['route']} {result['categories']} — {result['route_reason']}",
            "",
            f"> {answer}",
            "",
        ]
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report = REPORTS_DIR / f"rapport_{now:%Y-%m-%d_%H%M}.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n{passed}/{total} réussies — routage prédit {predicted_ok}/{total} — latence moyenne {latency / 1000:.1f} s")
    print(f"Rapport : {report}")
    return report


if __name__ == "__main__":
    asyncio.run(run())
