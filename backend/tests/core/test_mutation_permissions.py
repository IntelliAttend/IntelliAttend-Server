"""SECURITY-010: mutation routes carry an explicit permission dependency."""

from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]

ROUTERS = [
    "app/modules/allocation/router.py",
    "app/modules/departments/router.py",
]


def test_no_bare_authorize_on_mutation_routes():
    for rel in ROUTERS:
        text = (BACKEND / rel).read_text(encoding="utf-8")
        # Every remaining bare authorize() must be on a read handler.
        for block in text.split("@router."):
            if not block.strip():
                continue
            method = block.split("\n", 1)[0]
            if method.startswith(("post", "put", "patch", "delete")):
                assert "Depends(authorize(permissions=" in block, f"{rel}: {method} has no permission gate"
