"""Interface en ligne de commande.

Exemples :
    poetry run python -m app.cli kb ingest
    poetry run python -m app.cli kb add chemin/vers/document.pdf
    poetry run python -m app.cli kb list
    poetry run python -m app.cli kb remove <doc_id>
    poetry run python -m app.cli kb search "délai de retour"
"""

import argparse
import json
from pathlib import Path


def run_kb(args: argparse.Namespace) -> None:
    """Commandes de gestion de la base de connaissances."""
    # Import tardif : le chargement du modèle d'embeddings prend quelques secondes
    from agent.rag import index, retrieve

    if args.kb_command == "ingest":
        for report in index.ingest_corpus():
            print_report(report)
    elif args.kb_command == "add":
        print_report(index.ingest_file(Path(args.path)))
    elif args.kb_command == "list":
        documents = index.list_documents()
        if not documents:
            print("Aucun document indexé. Lancez : kb ingest")
        for document in documents:
            print(f"{document['doc_id']}  {document['filename']:<35} {document['format']:<4} {document['chunks']} chunks")
    elif args.kb_command == "remove":
        removed = index.remove_document(args.doc_id)
        print(f"{removed} chunk(s) supprimé(s)." if removed else "Document introuvable.")
    elif args.kb_command == "search":
        print(json.dumps(retrieve.search_policies(args.query), ensure_ascii=False, indent=2))


def print_report(report: dict) -> None:
    """Affiche le rapport d'ingestion d'un document."""
    print(f"{report['filename']:<35} {report['status']:<12} {report.get('chunks', 0)} chunks")
    for suspect in report.get("suspects", []):
        print(f"   ⚠ chunk {suspect['chunk_index']} NON indexé (injection suspectée) : {suspect['motifs']}")


def build_parser() -> argparse.ArgumentParser:
    """Définit les sous-commandes de la CLI."""
    parser = argparse.ArgumentParser(prog="varotra", description="Assistant SAV Varotra Mahomby")
    commands = parser.add_subparsers(dest="command", required=True)

    kb = commands.add_parser("kb", help="Gestion de la base de connaissances")
    kb_commands = kb.add_subparsers(dest="kb_command", required=True)
    kb_commands.add_parser("ingest", help="Ingère tout le corpus (data/corpus)")
    kb_add = kb_commands.add_parser("add", help="Ajoute un document")
    kb_add.add_argument("path")
    kb_commands.add_parser("list", help="Liste les documents indexés")
    kb_remove = kb_commands.add_parser("remove", help="Supprime un document")
    kb_remove.add_argument("doc_id")
    kb_search = kb_commands.add_parser("search", help="Recherche dans le corpus (test du RAG)")
    kb_search.add_argument("query")
    return parser


def main() -> None:
    """Point d'entrée."""
    args = build_parser().parse_args()
    if args.command == "kb":
        run_kb(args)


if __name__ == "__main__":
    main()
