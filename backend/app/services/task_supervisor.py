"""Backward-compat wrapper. Use app.services.runtime_supervisor instead."""

from app.services.runtime_supervisor import RuntimeSupervisor, supervisor

TaskSupervisor = RuntimeSupervisor
