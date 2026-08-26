"""Backward-compat wrapper. Use app.services.board_runtime instead."""

from app.services.board_runtime import BoardRuntime, board_runtime

BoardManager = BoardRuntime
board_manager = board_runtime
