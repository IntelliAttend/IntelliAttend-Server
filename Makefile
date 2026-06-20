# IntelliAttend Project Makefile

.PHONY: up down restart logs test-backend test-presence test-all format lint check-security clean help

help:
	@echo "IntelliAttend Management Commands:"
	@echo "  up              Start all services in detached mode"
	@echo "  down            Stop and remove all containers"
	@echo "  restart         Restart all services"
	@echo "  logs            Follow logs from all services"
	@echo "  test-backend    Run tests for the backend service"
	@echo "  test-presence   Run tests for the presence service"
	@echo "  test-all        Run tests for all services"
	@echo "  format          Run black and ruff auto-formatting"
	@echo "  lint            Run ruff linting"
	@echo "  check-security  Run bandit security scan"
	@echo "  clean           Clean up temporary files and caches"

up:
	./start.sh

down:
	docker compose down

restart:
	docker compose restart

logs:
	docker compose logs -f

rebuild:
	docker compose build titan-backend
	docker compose up -d

logs:
	docker compose logs -f

test-backend:
	docker exec titan-backend pytest /app/tests

test-presence:
	docker exec presence-service pytest /app/tests

test-all: test-backend test-presence

format:
	pre-commit run black --all-files
	pre-commit run ruff --all-files

lint:
	pre-commit run ruff --all-files

check-security:
	pre-commit run bandit --all-files

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
	find . -type f -name "*.pyc" -delete
	rm -rf .pytest_cache .ruff_cache .mypy_cache .coverage htmlcov
