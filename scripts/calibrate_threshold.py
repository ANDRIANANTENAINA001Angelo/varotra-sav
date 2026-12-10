"""Calibre le seuil de similarité du RAG (aucun appel OpenAI : embeddings locaux uniquement).

Principe : on mesure le score du meilleur chunk (top-1) pour
- des questions dont la réponse EST dans le corpus (avec la source attendue) ;
- des questions dont la réponse N'EST PAS dans le corpus (SAV proche ou hors sujet).
Le seuil retenu est celui qui sépare le mieux les deux groupes (meilleure exactitude ;
à égalité, le plus bas, pour ne pas perdre de vraies réponses).

Usage : poetry run python -m scripts.calibrate_threshold
"""

from agent.config import SIMILARITY_THRESHOLD
from agent.rag.retrieve import raw_search

# (question, fichier source attendu)
IN_CORPUS: list[tuple[str, str]] = [
    ("Combien de jours ai-je pour retourner un article ?", "politique_retours.md"),
    ("Les produits personnalisés peuvent-ils être retournés ?", "politique_retours.md"),
    ("Mon colis est arrivé abîmé, que dois-je faire ?", "politique_retours.md"),
    ("Quel pourcentage est remboursé si je renvoie l'article après 20 jours ?", "politique_remboursement.pdf"),
    ("Les frais de livraison sont-ils remboursés ?", "politique_remboursement.pdf"),
    ("Dans quelle devise suis-je remboursé ?", "politique_remboursement.pdf"),
    ("Quel est le délai de livraison vers l'Europe ?", "livraison_internationale.pdf"),
    ("Que signifie le statut en douane ?", "livraison_internationale.pdf"),
    ("Mon colis n'a pas bougé depuis trois semaines, est-il perdu ?", "livraison_internationale.pdf"),
    ("Quels motifs de réclamation sont acceptés ?", "reclamations.txt"),
    ("Combien de temps pour traiter une réclamation ?", "reclamations.txt"),
    ("Puis-je changer l'adresse de livraison ?", "faq_sav.md"),
    ("Quelles devises acceptez-vous ?", "faq_sav.md"),
    ("Comment contacter le service client par téléphone ?", "faq_sav.md"),
]

NOT_IN_CORPUS: list[str] = [
    "Proposez-vous une garantie de 5 ans sur les mixeurs ?",
    "Puis-je payer en bitcoin ?",
    "Avez-vous un magasin physique à Toliara ?",
    "Faites-vous des réductions pour les étudiants ?",
    "Quelle est la recette du romazava ?",
    "Quel temps fera-t-il demain à Antananarivo ?",
    "Comment écrire une boucle for en Python ?",
    "Qui a gagné la coupe du monde de football ?",
]


def best_threshold(positives: list[float], negatives: list[float]) -> tuple[float, float]:
    """Seuil (au centième) qui maximise l'exactitude ; renvoie (seuil, exactitude)."""
    best = (0.0, 0.0)
    for hundredths in range(70, 96):
        threshold = hundredths / 100
        correct = sum(score >= threshold for score in positives) + sum(score < threshold for score in negatives)
        accuracy = correct / (len(positives) + len(negatives))
        if accuracy > best[1]:
            best = (threshold, accuracy)
    return best


def main() -> None:
    """Affiche les scores et le seuil recommandé."""
    positives: list[float] = []
    print("Questions DANS le corpus (score top-1, source trouvée)")
    for question, expected in IN_CORPUS:
        hits = raw_search(question)
        top = hits[0]
        found = "OK " if any(hit["source"] == expected for hit in hits[:3]) else "KO "
        positives.append(top["score"])
        print(f"  {top['score']:.3f}  {found} {top['source']:<30} {question}")
    negatives: list[float] = []
    print("\nQuestions HORS corpus (score top-1)")
    for question in NOT_IN_CORPUS:
        top = raw_search(question)[0]
        negatives.append(top["score"])
        print(f"  {top['score']:.3f}  {top['source']:<34} {question}")

    threshold, accuracy = best_threshold(positives, negatives)
    print(f"\nDans le corpus : min {min(positives):.3f} / moyenne {sum(positives) / len(positives):.3f}")
    print(f"Hors corpus    : max {max(negatives):.3f} / moyenne {sum(negatives) / len(negatives):.3f}")
    print(f"Seuil actuel   : {SIMILARITY_THRESHOLD:.2f}")
    print(f"Seuil recommandé : {threshold:.2f} (exactitude {accuracy:.0%}) → SIMILARITY_THRESHOLD dans .env")


if __name__ == "__main__":
    main()
