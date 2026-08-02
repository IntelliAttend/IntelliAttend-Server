"""Backward-compat wrapper. Use app.services.runtime_state_store instead."""

from app.services.runtime_state_store import RuntimeStateStore, runtime_state_store

RuntimeStateManager = RuntimeStateStore
runtime_state = runtime_state_store
