# Commandes du projet Varotra Mahomby SAV (indentation par tabulations)
PY = poetry run python

.PHONY: install seed pdfs ingest store services chat api calibrate eval test deploy status

install:
	poetry install

seed:
	$(PY) -m scripts.seed_db

pdfs:
	$(PY) -m scripts.make_pdfs

ingest:
	$(PY) -m app.cli kb ingest

store:
	poetry run mcp dev mcp_servers/store/server.py

services:
	$(PY) -m mcp_servers.services.server

chat:
	$(PY) -m app.cli chat --customer $(or $(CUSTOMER),C001) --verbose

api:
	poetry run uvicorn app.api:app --host 127.0.0.1 --port 8000

calibrate:
	$(PY) -m scripts.calibrate_threshold

eval:
	$(PY) -m eval.run_eval

test:
	poetry run pytest -q

deploy:
	bash deploy/deploy.sh

status:
	-systemctl --no-pager status varotra-services varotra-api | head -n 30
	-tail -n 5 logs/*.jsonl
