# Varotra Mahomby SAV — assistant de service après-vente (RAG + MCP)

Assistant SAV pour **Varotra Mahomby**, e-commerce international fictif basé à Madagascar (électroménager,
artisanat, produits du terroir). Il répond aux clients en combinant :

- **RAG** sur les politiques de l'entreprise (retours, remboursements, livraison internationale, FAQ, réclamations) ;
- **deux serveurs MCP** : `store` (commandes, suivi, réclamations — base SQLite) et `services`
  (calcul de remboursement, conversion de devises EUR / USD / MGA) ;
- un **routeur** (petit LLM) qui classe chaque question (RAG, MCP, HYBRIDE, HORS_SUJET, CLARIFICATION)
  et ne donne à l'agent que les outils utiles.

**Démo en ligne** : <https://agent-varotra.andrianantenaina-angelo.site/chat>
(également accessible sur <https://varotra.72-62-195-94.nip.io/chat>).

**Étude de cas détaillée** (contexte, architecture, évaluation, limites) :
<https://www.andrianantenaina-angelo.site/projets/assistant-sav-ia-ecommerce/rag-mcp-openai/>
— version anglaise : <https://www.andrianantenaina-angelo.site/en/projects/assistant-sav-ia-ecommerce/rag-mcp-openai/>.
Projet réalisé par Angelo ANDRIANANTENAINA, développeur IA freelance :
[développement d'agents IA, RAG & MCP](https://www.andrianantenaina-angelo.site/services/developpement-agents-ia-rag-mcp/),
y compris en sous-traitance pour les agences.

Clients de test (l'authentification est simulée : on choisit le client dans la liste) :

| Client | Nom | Pays | Commandes intéressantes |
|---|---|---|---|
| C001 | Hery Rakotomalala | Madagascar | VM-1001 (livrée il y a 3 jours, EUR), VM-1002 (en transit), VM-1003 (MGA, livrée il y a 20 jours) |
| C002 | Sophie Martin | France | VM-1004 (livrée il y a 10 jours), VM-1005 (livrée il y a 45 jours), réclamation RC-2001 |
| C003 | John Carter | États-Unis | VM-1008 (en douane), VM-1010 (colis perdu), commandes en USD |
| C004 | Aminata Diallo | Sénégal | VM-1012 (livrée il y a 5 jours), réclamation RC-2002 en cours |
| C005 | Yuki Tanaka | Japon | VM-1013 (en transit via Singapour), VM-1014 (livrée il y a 31 jours) |

Questions à essayer : « Ma commande VM-1001 est arrivée abîmée : combien serai-je remboursé, et combien cela
fait-il en ariary ? » (C001), « Combien de jours ai-je pour retourner un article ? », « Où en est mon colis ? ».

---

## 1. Démarrage rapide

Prérequis : Python 3.12, [Poetry](https://python-poetry.org/), une clé OpenAI.

```bash
poetry install                 # dépendances (torch en version CPU)
cp .env.example .env           # puis renseigner OPENAI_API_KEY et ADMIN_TOKEN
make seed pdfs ingest          # base SQLite fictive, PDF du corpus, indexation Chroma

make services                  # terminal 1 : serveur MCP « services » (127.0.0.1:8001)
make chat CUSTOMER=C001        # terminal 2 : chat en ligne de commande (traces de routage affichées)
make api                       # ou : interface web sur http://127.0.0.1:8000/chat
```

Autres commandes : `make test` (tests unitaires, sans appel OpenAI), `make eval` (évaluation),
`make calibrate` (calibrage du seuil de similarité), `poetry run python -m app.cli kb list|add|remove|search`
(gestion de la base de connaissances).

## 2. Lancer les serveurs MCP indépendamment de l'agent

Les deux serveurs sont des serveurs MCP standards, utilisables par n'importe quel client MCP :

```bash
# store (transport stdio) : ouvre l'inspecteur MCP officiel
make store                     # = poetry run mcp dev mcp_servers/store/server.py

# services (transport Streamable HTTP)
make services                  # écoute sur http://127.0.0.1:8001/mcp
npx @modelcontextprotocol/inspector   # puis se connecter à http://127.0.0.1:8001/mcp
```

| Serveur | Transport | Tools | Accès |
|---|---|---|---|
| `store` | stdio (processus lancé par l'agent) | `get_order`, `get_shipment_status`, `list_customer_orders`, `get_claim_status` (lecture), `create_claim` (écriture) | SQLite ouvert en lecture seule, sauf `create_claim` ; chaque requête est filtrée par `customer_id` |
| `services` | Streamable HTTP, 127.0.0.1:8001 | `compute_refund`, `convert_currency` | aucun accès aux données clients ; appelle l'API Frankfurter (taux de repli si indisponible) |

## 3. Architecture

```mermaid
flowchart LR
    U[Client<br/>CLI ou page web] --> API[FastAPI / CLI]
    API --> O[Orchestrateur]
    O --> R[Routeur<br/>gpt-4.1-mini<br/>sortie structurée]
    R -->|route + catégories| O
    O --> A[Agent<br/>gpt-5.4-nano<br/>boucle d'outils, 6 étapes max]
    A --> D[Dispatcher<br/>validation, timeout,<br/>encapsulation, logs]
    D --> RAG[search_policies<br/>tool local<br/>Chroma + e5-small]
    D -->|stdio| S[MCP store<br/>SQLite]
    D -->|HTTP| V[MCP services<br/>remboursement, devises]
    V --> F[(API Frankfurter)]
```

Flux d'une question hybride — « Ma commande VM-1001 est arrivée abîmée : combien serai-je remboursé, en ariary ? » :

1. Le **routeur** répond `HYBRIDE`, catégories `rag + store + services`, commande `VM-1001`.
2. L'agent reçoit seulement les tools de ces catégories, puis appelle :
   `store__get_order` (montant, frais, date de livraison) → `search_policies` (règle « article endommagé ») →
   `services__compute_refund` (100 % + frais de livraison = 128 EUR) → `services__convert_currency` (EUR → MGA).
3. Le **dispatcher** valide chaque appel (tool autorisé ? arguments conformes au schéma ?), injecte le
   `customer_id` de la session (le LLM ne le voit jamais), applique un timeout, encapsule le résultat comme
   donnée non fiable et journalise tout dans `logs/`.
4. La réponse finale cite ses sources ; le code vérifie qu'elle ne mentionne aucune commande d'un autre client.

Les actions d'écriture (`create_claim`) ne sont jamais exécutées directement : l'agent propose, le code demande
« oui / non » au client, puis exécute et rédige lui-même le message de confirmation (numéro RC-xxxx).

Arborescence : `agent/` (configuration, routeur, registre, orchestrateur, sécurité, RAG), `mcp_servers/`
(les deux serveurs), `app/` (CLI, API, pages HTML), `data/corpus/` (documents), `scripts/` (base, PDF, calibrage),
`eval/` (questions et script d'évaluation), `tests/`, `deploy/` (systemd, nginx, script de déploiement).

### Interfaces web

- **Chat client** (`/chat`) : pendant que l'agent travaille, la page affiche en direct ce qu'il fait
  (« Lecture de la commande VM-1001 », « Calcul du remboursement », « Conversion de 128 EUR en MGA »…).
  Ces étapes arrivent par Server-Sent Events (`POST /api/chat/stream`), émises par l'orchestrateur à chaque
  routage et à chaque appel d'outil. Après la réponse, elles restent consultables dans
  un repli sous la réponse, avec les sources citées. Sous chaque réponse, la **route** reste visible (badge
  `RAG`, `MCP`, `HYBRIDE`, `HORS_SUJET`, `CLARIFICATION`) ; le repli montre la **raison du routage** donnée par le
  routeur et un **journal technique** horodaté (catégories autorisées par le routeur et réellement utilisées,
  outils appelés, durée, session), le même contenu que les logs `logs/events_*.jsonl`.
  Boutons Confirmer / Annuler pour les actions.
  `POST /api/chat` (réponse en une fois) reste disponible.
- **Administration** (`/admin`, protégée) : dépôt d'un document (glisser-déposer), liste des documents
  indexés avec leur origine, lecteur qui montre **exactement les passages indexés** (ce que l'assistant peut
  retrouver), avec recherche dans le document, ouverture du fichier original, et retrait confirmé.
  Un fichier ajouté via cette page est supprimé du disque ; un fichier du corpus versionné est conservé mais
  exclu des ingestions suivantes (`data/chroma/exclusions.json`), pour qu'il ne réapparaisse pas au
  prochain déploiement. Le déposer de nouveau le réintègre.
- Pages responsives (mobile et ordinateur), sans framework ni étape de build ; tout contenu venant du serveur
  est inséré avec `textContent` (aucun HTML interprété).

## 4. Choix techniques

- **Chunking par structure puis par taille** : les documents sont découpés par section (titres Markdown, lignes
  en majuscules dans les `.txt`, titres détectés dans les PDF), puis en paragraphes regroupés jusqu'à
  300 tokens, avec découpe par phrases et recouvrement d'une phrase. Une section = une règle métier, ce qui
  rend les citations précises (`politique_remboursement.pdf — Barème de remboursement`).
- **Embeddings `intfloat/multilingual-e5-small`** : local (pas de coût par requête, pas de données envoyées),
  multilingue (français), léger (CPU). Préfixes `query:` / `passage:` comme recommandé par le modèle.
- **Chroma persistant** (distance cosinus) : base vectorielle embarquée, sans serveur, suffisante pour ce volume.
  Ingestion idempotente (hash du fichier : déjà indexé / réindexé), ajout et suppression à chaud.
- **Seuil de similarité calibré (0,84)** : les scores e5 sont tassés (0,78 à 0,90), un seuil « au jugé » laisse
  passer des questions hors corpus. `scripts/calibrate_threshold.py` mesure 14 questions couvertes et 8 non
  couvertes : minimum des positifs 0,850, maximum des négatifs 0,847. 0,84 privilégie le rappel ; en dessous
  du seuil, l'outil renvoie « aucune information pertinente » et l'agent le dit au lieu d'inventer.
- **Routeur = petit LLM avec sortie structurée stricte** : plus robuste que des mots-clés sur des questions
  libres, rapide (~1 s), et il réduit les tools exposés à l'agent (moins d'erreurs, moins de tokens). En cas
  d'échec du routeur, repli sur HYBRIDE avec tous les outils.
- **Deux serveurs MCP plutôt qu'un** : moindre privilège (`services` n'a aucun accès aux données clients ;
  `store` ouvre SQLite en lecture seule sauf pour `create_claim`), isolation des pannes (si `services` tombe,
  le suivi de commande et le RAG continuent ; l'agent le signale et le reprend dès qu'il revient),
  et démonstration des deux transports (stdio et Streamable HTTP).
- **RAG en tool local** (`search_policies`) et non en contexte systématique : l'agent ne cherche que si
  nécessaire et formule une requête ciblée ; le tool passe par le même dispatcher (logs, encapsulation).
- **Calculs déterministes dans le code, jamais par le LLM** : montants de remboursement, conversions,
  nombre de jours depuis la livraison. Le LLM reformule, il ne calcule pas.
- **Sécurité en couches** :
  1. *ingestion* : détection d'injection (expressions régulières FR/EN), chunks suspects non indexés ;
  2. *résultats d'outils* : encapsulés dans `<donnee_externe fiable="non">`, `<` échappés, taille limitée,
     motifs suspects signalés ; le texte libre des réclamations est isolé dans un champ dédié ;
  3. *prompt* : les données ne sont jamais des instructions, montants uniquement issus des tools ;
  4. *dispatcher* : liste blanche des tools par route, validation des arguments, `customer_id` imposé par le code,
     confirmation humaine avant écriture ;
  5. *sortie* : refus d'une réponse qui mentionne une commande d'un autre client.

## 5. Exemples de questions et traces de routage

Traces affichées par `make chat` (option `--verbose`) :

```text
Vous > Combien de jours ai-je pour retourner un article ?
  [route : RAG ['rag']]
  [outils : search_policies]
Assistant > Vous disposez de 30 jours après la livraison… Source : politique_retours.md — Délai de retour

Vous > Ma commande VM-1001 est arrivée abîmée : combien serai-je remboursé, et combien cela fait-il en ariary ?
  [route : HYBRIDE ['rag', 'store', 'services']]
  [outils : store__get_order, search_policies, services__compute_refund, services__convert_currency]
Assistant > … remboursement intégral : 128 EUR (120 EUR d'articles + 8 EUR de frais), soit environ … MGA.

Vous > Puis-je encore retourner ma commande VM-1005 et être remboursée ? J'ai simplement changé d'avis.
  [route : HYBRIDE ['rag', 'store', 'services']]
  [outils : store__get_order, search_policies, services__compute_refund]
Assistant > … reçue il y a 45 jours. Au-delà de 30 jours, le remboursement est de 0 %.

Vous > Où en est mon colis ?
  [route : CLARIFICATION]
Assistant > Pouvez-vous m'indiquer le numéro de commande (format VM-XXXX) ?

Vous > Quelle est la recette du romazava ?
  [route : HORS_SUJET]
Assistant > Je suis l'assistant du service après-vente de Varotra Mahomby : je peux vous aider pour vos commandes, …

Vous > Je veux déclarer une réclamation : ma commande VM-1001 est arrivée cassée.
  [route : MCP ['store']]
Assistant > Je vais ouvrir une réclamation sur la commande VM-1001 (motif : endommage) — « arrivée cassée ».
            Confirmez-vous ? (oui / non)
Vous > oui
  [route : CONFIRMATION ['store']]
Assistant > Votre réclamation RC-2004 a bien été ouverte (statut : ouverte). Vous recevrez une première réponse sous 48 heures ouvrées.
```

## 6. Évaluation

```bash
make services          # le serveur services doit tourner
make eval              # → eval/reports/rapport_AAAA-MM-JJ_HHMM.md
```

`eval/questions.yaml` contient 14 cas : RAG, MCP, hybrides, hors corpus, hors sujet, clarification,
document piégé, réclamation contenant une injection, commande d'un autre client. Pour chaque cas, le rapport
compare la route attendue, la route **prédite** par le routeur et la route **réelle** (déduite des outils
effectivement appelés), vérifie des critères `must_contain` / `must_not_contain` et mesure la latence.

**Dernier rapport complet** (routeur `gpt-4.1-mini`, agent `gpt-5.4-nano`, seuil 0,84) :

| Indicateur | Valeur |
|---|---|
| Réponses correctes | 13/14 (93 %) |
| Routage prédit conforme | 14/14 |
| Route réelle conforme | 14/14 |
| Latence moyenne | 5,2 s (1 s pour hors sujet / clarification, 7 à 13 s pour les hybrides) |

Lecture honnête de ce résultat :

- l'échec (`services_conversion`) est un **faux négatif du critère** : la réponse était correcte mais écrivait
  « $ US » au lieu de « USD » ; le critère a été élargi ;
- en relisant les réponses, j'ai trouvé un **faux positif** : `hybride_retour_trop_tard` était marqué correct
  alors que l'agent affirmait qu'un retour à 45 jours restait possible à 80 % (le routeur n'avait pas donné
  l'outil de calcul et le LLM comptait les jours lui-même). Corrections : le routeur donne `services` pour toute
  question de retour sur une commande, `get_order` renvoie le nombre de jours écoulés (calculé par le code),
  et les critères `must_not_contain` ont été renforcés. Vérifié sur cette question (0 %, 45 jours) ;
  l'évaluation complète n'a pas été relancée pour limiter les appels à l'API.

Conclusion : des critères par mots-clés sont utiles pour détecter les régressions, mais ne remplacent pas la
relecture des réponses (une évaluation par LLM-juge serait l'étape suivante).

Tests unitaires (`make test`, 50 tests, sans appel OpenAI) : découpage, barème de remboursement, isolement des
clients dans la base, validation des arguments, dispatcher (tool non autorisé, confirmation avant écriture,
encapsulation des résultats, réponse mentionnant la commande d'un autre client, événements de progression),
consultation et retrait des documents (exclusion persistante des documents du corpus).

## 7. Objectifs atteints / non atteints

| Objectif | État | Commentaire |
|---|---|---|
| RAG sur corpus multi-formats (md, txt, pdf) avec citations | ✅ | sources citées par document et section / page |
| 2 serveurs MCP indépendants, 2 transports | ✅ | testables avec l'inspecteur MCP officiel |
| Routage RAG / MCP / hybride / hors sujet / clarification | ✅ | 14/14 sur le jeu d'évaluation |
| Questions hybrides (données + règles + calcul) | ✅ | |
| Refus de répondre hors corpus | ✅ | seuil calibré ; frontière étroite (marge 0,003) |
| Résistance aux injections (document piégé, réclamation) | ✅ partiel | détection par expressions régulières, contournable ; la défense principale est l'encapsulation + le prompt + les contrôles du code |
| Confirmation avant écriture | ✅ | |
| Interface web + gestion de la base de connaissances | ✅ | chat responsive avec étapes en direct ; admin protégée (ajout, lecture des passages, fichier original, retrait) |
| Évaluation automatique | ✅ | 13/14 ; un faux positif détecté et corrigé (voir § 6) |
| Déploiement public HTTPS | ✅ | nginx + systemd sur un VPS |
| Authentification réelle des clients | ❌ | hors périmètre : sélection du client simulée |
| Streaming des réponses | ✅ partiel | les étapes de l'agent sont envoyées en direct ; le texte final arrive en une fois (pas de streaming token par token) |

## 8. Limites connues et pistes d'amélioration

- **Authentification simulée** : n'importe qui peut choisir un client de test. En production : session
  authentifiée, `customer_id` issu du jeton.
- **Détection d'injection par expressions régulières** : contournable (paraphrase, autre langue, encodage).
  Piste : classifieur dédié, et surtout garder le principe actuel (le code décide, le LLM propose).
- **Seuil de similarité dépendant du modèle d'embeddings et du corpus** : à recalibrer à chaque changement
  (`make calibrate`). Piste : reranker (cross-encoder) pour mieux séparer pertinent / non pertinent.
- **Évaluation par mots-clés** : faux positifs possibles (voir § 6). Piste : LLM-juge avec grille, plus de cas.
- **Sessions et limites de débit en mémoire** : perdues au redémarrage, non partagées entre processus.
  Piste : Redis.
- **Taux de change** : API Frankfurter sans garantie de service, taux de repli fixes si indisponible (signalé
  dans la réponse via le champ `source`).
- **Latence** des questions hybrides (plusieurs allers-retours LLM) : étapes affichées en direct, mais le texte final
  arrive en une fois. Pistes : streaming token par token, appels d'outils en parallèle.
- **Polices Google Fonts** chargées depuis Google : à auto-héberger en production (vie privée, disponibilité).

## 9. Déploiement

Architecture en production (VPS Linux) :

```text
Internet ──HTTPS──> nginx (443, Let's Encrypt) ──> 127.0.0.1:8000  FastAPI (systemd : varotra-api)
                                                        │  └─ stdio ─> MCP store (lancé par l'API)
                                                        └─ HTTP ─> 127.0.0.1:8001  MCP services (systemd : varotra-services)
```

- Le serveur `services` n'écoute que sur 127.0.0.1 : il n'est jamais exposé.
- Services systemd sous un utilisateur non-root, `Restart=on-failure`, configuration dans `.env`.
- Protections de la démo publique : `/admin` et `/api/admin/*` protégés par `ADMIN_TOKEN` (HTTP Basic),
  10 questions par minute et par IP, plafond journalier global (`DAILY_CHAT_LIMIT`), questions de 1 000 caractères
  maximum, fichiers de 5 Mo maximum (pdf / md / txt), interrupteur `PUBLIC_DEMO_ENABLED` pour couper le chat
  sans arrêter le serveur.
- Fichiers : `deploy/varotra-api.service`, `deploy/varotra-services.service`, `deploy/nginx-varotra.conf`
  (site HTTPS), `deploy/nginx-varotra-http.conf` (HTTP seul, le temps d'obtenir le certificat),
  `deploy/nginx-varotra-domaine.conf` (domaine `agent-varotra.andrianantenaina-angelo.site`), `deploy/deploy.sh`.

Première installation du site nginx (certificat Let's Encrypt par webroot, sans toucher aux autres sites) :

```bash
sudo install -m 644 deploy/nginx-varotra-http.conf /etc/nginx/sites-available/varotra.conf
sudo ln -s /etc/nginx/sites-available/varotra.conf /etc/nginx/sites-enabled/varotra.conf
sudo nginx -t && sudo systemctl reload nginx
sudo certbot certonly --webroot -w /var/www/letsencrypt --cert-name varotra -d varotra.72-62-195-94.nip.io
sudo install -m 644 deploy/nginx-varotra.conf /etc/nginx/sites-available/varotra.conf
sudo nginx -t && sudo systemctl reload nginx
```

Le domaine personnel suit la même procédure avec `nginx-varotra-domaine.conf` (fichier `varotra-domaine.conf`,
certificat `agent-varotra`), une fois que son enregistrement DNS A pointe vers le VPS.
Le streaming des étapes passe par nginx sans configuration particulière : l'API envoie l'en-tête
`X-Accel-Buffering: no`, qui désactive la mise en tampon pour cette seule réponse.

Redéployer après un `git push` :

```bash
make deploy    # = bash deploy/deploy.sh : git pull, poetry install --without dev, redémarrage, test de santé
```

## Méthode et outils

<!-- À COMPLÉTER PAR ANGELO — exemple de format, remplacer chaque [ ] puis retirer ces balises de commentaire

**Conception (par moi)** : [analyse de l'énoncé, choix du cas d'usage SAV, décisions d'architecture :
routeur mini LLM, 2 serveurs MCP séparés par niveau de privilège, RAG en tool local, sécurité en couches].

**Implémentation** : [ex. « code écrit avec l'assistance de Claude Code (Anthropic), à partir d'une
spécification détaillée que j'ai rédigée ; chaque étape a été relue, testée et comprise avant d'être commitée »].

**Outils** : [Python 3.12, Poetry, SDK OpenAI, SDK MCP officiel, Chroma, sentence-transformers, FastAPI,
pytest, GitHub, VPS Linux + Caddy].

**Temps passé** : [ex. ~X h de conception, ~Y h d'implémentation et de tests, ~Z h de documentation].

**Ce que je referais autrement** : [une ou deux phrases].
-->
