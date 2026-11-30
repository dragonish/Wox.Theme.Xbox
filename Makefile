ifeq ($(OS),Windows_NT)
PYTHON ?= python
else
PYTHON ?= python3
endif

.PHONY: help build pr-docs

PR_ARGS ?=

help:
	@echo "Available commands:"
	@echo "  make build   - Build theme package"
	@echo "  make pr-docs - Generate store entry and PR description in docs/"

build:
	$(PYTHON) -m zipfile -c template.wox-theme theme.json assets

pr-docs:
	$(PYTHON) scripts/generate-store-pr.py $(PR_ARGS)
