"""Découpage des paragraphes en chunks de taille bornée (en tokens).

Stratégie (voir README) :
1. on regroupe les paragraphes de façon gloutonne tant que le chunk reste ≤ max_tokens ;
2. un paragraphe qui ferait dépasser la limite ouvre le chunk suivant ;
3. un paragraphe trop long à lui seul est découpé en phrases (jamais au milieu d'une phrase) ;
4. chaque nouveau chunk reprend la dernière phrase du précédent (recouvrement d'une phrase).

Le compteur de tokens est passé en paramètre : en production c'est le tokenizer du modèle
d'embeddings (e5), dans les tests unitaires un simple comptage de mots.
"""

import re
from collections.abc import Callable

TokenCounter = Callable[[str], int]

# Fin de phrase : . ! ? … suivi d'un espace et d'une majuscule, d'un chiffre ou d'une puce
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+(?=[A-ZÀ-ÖØ-Þ0-9«(\-•])")


def split_sentences(text: str) -> list[str]:
    """Découpe un texte en phrases (heuristique simple sur la ponctuation)."""
    return [sentence.strip() for sentence in _SENTENCE_END.split(text.strip()) if sentence.strip()]


def chunk_paragraphs(paragraphs: list[str], count_tokens: TokenCounter, max_tokens: int) -> list[str]:
    """Regroupe des paragraphes en chunks d'au plus `max_tokens` tokens.

    Seule exception à la limite : une phrase isolée plus longue que `max_tokens`
    forme un chunk à elle seule (on préfère dépasser plutôt que couper une phrase).
    """
    # 1. Unités de base : paragraphes, ou phrases pour les paragraphes trop longs
    units: list[str] = []
    for paragraph in paragraphs:
        if count_tokens(paragraph) <= max_tokens:
            units.append(paragraph)
        else:
            units.extend(split_sentences(paragraph))

    # 2. Regroupement glouton avec recouvrement d'une phrase
    chunks: list[str] = []
    current: list[str] = []
    for unit in units:
        candidate = "\n\n".join(current + [unit])
        if current and count_tokens(candidate) > max_tokens:
            finished = "\n\n".join(current)
            chunks.append(finished)
            current = []
            last_sentence = split_sentences(finished)[-1]
            # Recouvrement seulement s'il apporte du contexte et tient dans la limite
            if last_sentence != finished and count_tokens(last_sentence + "\n\n" + unit) <= max_tokens:
                current.append(last_sentence)
        current.append(unit)
    if current:
        chunks.append("\n\n".join(current))
    return chunks
