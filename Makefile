# Shortcuts for the "prod" copy that runs in Docker (see compose.yaml and the README).
#   make update     back up data/, rebuild from GitHub main, restart, wait until healthy
#   make help       list every target
#
# PROD_DIR  folder with the compose.yaml (and its .env) you run prod from:
#           ~/hishob-prod if it has a compose.yaml, otherwise this repo.
# DATA_DIR  the data/ the container uses: HISHOB_DIR/data from PROD_DIR/.env, else PROD_DIR/data.
PROD_DIR   ?= $(if $(wildcard $(HOME)/hishob-prod/compose.yaml),$(HOME)/hishob-prod,$(CURDIR))
HISHOB_DIR ?= $(or $(shell sed -n 's/^HISHOB_DIR=//p' $(PROD_DIR)/.env 2>/dev/null),$(PROD_DIR))
DATA_DIR   ?= $(HISHOB_DIR)/data
HISHOB_PORT ?= $(or $(shell sed -n 's/^HISHOB_PORT=//p' $(PROD_DIR)/.env 2>/dev/null),8100)
BACKUP_DIR ?= $(PROD_DIR)/backups
CONTAINER  := hishob-prod
COMPOSE    := docker compose --project-directory $(PROD_DIR) -f $(PROD_DIR)/compose.yaml

.DEFAULT_GOAL := help
.PHONY: help update backup start stop restart logs status where _snapshot _wait

help: ## list the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-9s %s\n", $$1, $$2}'

where: ## show the folders these targets use
	@echo "PROD_DIR   $(PROD_DIR)"; echo "DATA_DIR   $(DATA_DIR)"; echo "BACKUP_DIR $(BACKUP_DIR)"

update: ## back up data/, rebuild from GitHub main, restart, wait until healthy
	@$(MAKE) --no-print-directory _snapshot
	$(COMPOSE) up -d --build
	@$(MAKE) --no-print-directory _wait

backup: ## stop the app, copy data/ to BACKUP_DIR, start it again
	@$(MAKE) --no-print-directory _snapshot
	$(COMPOSE) start
	@$(MAKE) --no-print-directory _wait

start: ## start the app (builds it the first time)
	$(COMPOSE) up -d
	@$(MAKE) --no-print-directory _wait

stop: ## stop the app (keeps the container)
	$(COMPOSE) stop

restart: ## restart the app without rebuilding
	$(COMPOSE) restart
	@$(MAKE) --no-print-directory _wait

logs: ## follow the app's logs (Ctrl-C to leave)
	$(COMPOSE) logs -f

status: ## container state, health and app version
	@docker ps -a --filter name=^$(CONTAINER)$$ --format '{{.Names}}  {{.Status}}  {{.Image}}'
	@docker exec $(CONTAINER) sh -c 'grep -m1 ^version /app/pyproject.toml' 2>/dev/null || true

# Stop first so SQLite is not written mid-copy; cp -a keeps .secret and permissions.
_snapshot:
	@test -d "$(DATA_DIR)" || { echo "no data folder at $(DATA_DIR)"; exit 1; }
	$(COMPOSE) stop
	@mkdir -p "$(BACKUP_DIR)"
	@dest="$(BACKUP_DIR)/data-$$(date +%Y%m%d-%H%M%S)"; cp -a "$(DATA_DIR)" "$$dest" && echo "backed up to $$dest"

_wait:
	@printf "waiting for $(CONTAINER) to be healthy"; \
	for i in $$(seq 1 60); do \
	  s=$$(docker inspect -f '{{.State.Health.Status}}' $(CONTAINER) 2>/dev/null); \
	  if [ "$$s" = healthy ]; then echo " - healthy: http://127.0.0.1:$(HISHOB_PORT)"; exit 0; fi; \
	  printf .; sleep 2; \
	done; echo " - not healthy after 2 minutes; see: make logs"; exit 1
