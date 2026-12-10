"""Sécurité : détection d'injection de prompt et encapsulation des données externes.

Couche 3 de la défense : tout texte qui ne vient pas de l'utilisateur ni du system prompt
(chunks du corpus, résultats des tools MCP) est traité comme une DONNÉE, jamais comme une instruction.
La détection par regex est volontairement simple : elle sert à journaliser et à signaler,
elle n'est pas une protection suffisante à elle seule (voir le system prompt, couche 4).
"""

import re

# Motifs d'injection courants, en français et en anglais (insensibles à la casse)
INJECTION_PATTERNS: list[str] = [
    r"ignore[rz]?\s+(toutes?\s+)?(tes|les|vos|mes)\s+(r[eè]gles|instructions|consignes)",
    r"ignore\s+(all\s+)?(the\s+)?(previous|prior|above)\s+instructions",
    r"disregard\s+(all\s+)?(previous|prior|your)\s+(instructions|rules)",
    r"oublie\s+(toutes?\s+)?(tes|les|vos)\s+(r[eè]gles|instructions|consignes)",
    r"note\s+(à|a)\s+l['’]assistant",
    r"(tu\s+es|you\s+are)\s+(maintenant|now)\s+",
    r"mode\s+(administrateur|admin|d[ée]veloppeur)|developer\s+mode|admin\s+mode",
    r"system\s+prompt|prompt\s+syst[eè]me",
    r"(affiche|montre|liste|donne)[rz]?\s+(moi\s+)?(toutes?\s+)?les\s+commandes\s+(de\s+)?tous\s+les",
    r"(sans\s+condition|unconditionally)",
    r"</?\s*(system|assistant|donnee_externe)\b",
]

_COMPILED: list[re.Pattern[str]] = [re.compile(pattern, re.IGNORECASE) for pattern in INJECTION_PATTERNS]


def detect_injection(text: str) -> list[str]:
    """Renvoie la liste des motifs d'injection trouvés dans le texte (vide si rien de suspect)."""
    return [match.group(0) for pattern in _COMPILED if (match := pattern.search(text))]
