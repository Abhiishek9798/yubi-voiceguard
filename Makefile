.PHONY: setup test benchmark evaluate run-api run-ui docker-build docker-run clean

PYTHON ?= python3
VENV_DIR := .venv
VENV_PY := $(VENV_DIR)/bin/python
VENV_PIP := $(VENV_DIR)/bin/pip
VENV_PYTEST := $(VENV_DIR)/bin/pytest
VENV_UVICORN := $(VENV_DIR)/bin/uvicorn
VENV_STREAMLIT := $(VENV_DIR)/bin/streamlit

setup:
	@if [ ! -d "$(VENV_DIR)" ]; then $(PYTHON) -m venv $(VENV_DIR); fi
	@$(VENV_PY) -c "import fastapi, pydantic, uvicorn, streamlit, pytest, requests" 2>/dev/null || $(VENV_PIP) install -r requirements.txt

test: setup
	$(VENV_PYTEST) -v

benchmark: setup
	PYTHONPATH=src:. $(VENV_PY) scripts/benchmark.py

evaluate: setup
	$(VENV_PYTEST) -v
	PYTHONPATH=src:. $(VENV_PY) scripts/evaluate_e2e.py
	PYTHONPATH=src:. $(VENV_PY) scripts/benchmark.py

run-api: setup
	PYTHONPATH=src:. $(VENV_UVICORN) voiceguard.api:app --reload --port 8000

run-ui: setup
	PYTHONPATH=src:. $(VENV_STREAMLIT) run app_ui.py --server.port 8501

docker-build:
	docker compose build

docker-run:
	docker compose up --build

clean:
	rm -rf .pytest_cache __pycache__ src/voiceguard/__pycache__ tests/__pycache__ scripts/__pycache__ *.db
