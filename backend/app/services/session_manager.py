"""Backward-compat wrapper. Use app.services.session_engine instead."""

from app.services.session_engine import SessionEngine, SessionHandle, session_engine

SessionManager = SessionEngine
session_manager = session_engine
