# Contributing to IntelliAttend

Welcome to the IntelliAttend development team! This guide will help you get started with our production-ready engineering standards.

## 🛠️ Local Development Setup

To make setup as fast as possible, we use Docker and a shared `Makefile`.

1.  **Clone the Repository**
2.  **Initialize Development Environment**
    ```bash
    # Create virtual environment and install dev tools
    python3 -m venv .venv
    source .venv/bin/activate
    pip install pre-commit black ruff bandit mkdocs-material
    ```
3.  **Spin Up the Stack**
    ```bash
    make up
    ```
    This launches the Backend, Presence Service, Redis, and Firestore Emulator.

## 🏛️ Project Standards

### 1. The Iron Gate (Pre-commit)
We use `pre-commit` to ensure all code meets our standards before it is committed.
- Hooks run: `black` (formatting), `ruff` (linting), `bandit` (security).
- Commit messages are checked for **Conventional Commits** (e.g., `feat:`, `fix:`, `chore:`).

### 2. Task Automation (Makefile)
Always use the `Makefile` for common tasks:
- `make up` - Start containers.
- `make test-all` - Run full test suite.
- `make format` - Force reformat all files.

## 🚀 Pull Request Process

1.  Create a branch from `main`.
2.  Ensure your code passes all local checks (`pre-commit run --all-files`).
3.  Open a Pull Request.
4.  Your PR will be automatically deployed to the **Staging Environment** for verification.
5.  Once approved, it will be merged into `main`.

## 📚 Documentation
Documentation is managed via MkDocs.
To view docs locally:
```bash
mkdocs serve
```
Then visit `http://localhost:8000`.

---
*Happy Coding!*
