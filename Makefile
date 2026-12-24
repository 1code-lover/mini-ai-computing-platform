BIND_HOST ?= 127.0.0.1
PORT ?= 8000

.PHONY: install dev test lint build docker-up docker-down k8s-apply

install:
	uv sync --python 3.12
	cd frontend && npm ci

dev:
	cd frontend && npm run build
	uv run uvicorn backend.app.main:app --host $(BIND_HOST) --port $(PORT) --workers 1 --reload

test:
	uv run ruff check backend tests
	uv run ruff format --check backend tests
	uv run pytest --cov=backend.app --cov-report=term-missing --cov-fail-under=90
	cd frontend && npm run test && npm run build

lint:
	uv run ruff check backend tests
	cd frontend && npx tsc --noEmit

build:
	cd frontend && npm run build

docker-up:
	docker compose up --build -d

docker-down:
	docker compose down

k8s-apply:
	kubectl apply -k deploy/k8s
