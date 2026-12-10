#!/usr/bin/env bash
# Redéploiement idempotent de Varotra Mahomby SAV sur le VPS.
# Usage : bash deploy/deploy.sh   (depuis le dossier du projet, utilisateur dev, sudo requis pour systemctl)
# Ne touche qu'aux services varotra-* : aucun autre service ni configuration nginx n'est modifié.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HEALTH_URL="http://127.0.0.1:8000/api/health"
cd "$PROJECT_DIR"
export HF_HUB_OFFLINE=1  # modèle d'embeddings déjà en cache local

echo "==> Mise à jour du code"
git pull --ff-only

echo "==> Dépendances (sans les outils de développement)"
poetry install --without dev --no-interaction

echo "==> Données (idempotent : base fictive recréée à l'identique, corpus déjà indexé ignoré)"
[ -f data/db/varotra.db ] || poetry run python -m scripts.seed_db
poetry run python -m app.cli kb ingest

echo "==> Services systemd"
for unit in varotra-services varotra-api; do
    if ! cmp -s "deploy/$unit.service" "/etc/systemd/system/$unit.service"; then
        sudo install -m 644 "deploy/$unit.service" "/etc/systemd/system/$unit.service"
        sudo systemctl daemon-reload
    fi
done
sudo systemctl enable --quiet varotra-services varotra-api
sudo systemctl restart varotra-services
sudo systemctl restart varotra-api

echo "==> Test de santé"
for attempt in $(seq 1 30); do
    if curl -fsS "$HEALTH_URL" > /dev/null 2>&1; then
        curl -fsS "$HEALTH_URL"; echo
        echo "Déploiement OK."
        exit 0
    fi
    sleep 2
done
echo "ÉCHEC : $HEALTH_URL ne répond pas. Voir : journalctl -u varotra-api -n 50" >&2
exit 1
