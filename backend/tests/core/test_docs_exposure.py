"""SECURITY-002: API docs are advertised only in development."""

import main as app_main


def test_docs_enabled_in_development():
    assert app_main._DOCS_ENABLED is True
    assert app_main.app.docs_url == "/docs"
    assert app_main.app.openapi_url == "/openapi.json"


def test_root_advertises_docs_only_when_enabled(monkeypatch):
    import asyncio

    monkeypatch.setattr(app_main, "_DOCS_ENABLED", False)
    body = asyncio.run(app_main.root())
    assert "docs" not in body
