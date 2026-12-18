"""SECURITY-010: mutation routes carry an explicit permission dependency."""

from pathlib import Path
import re

BACKEND = Path(__file__).resolve().parents[2]
MODULES = BACKEND / "app" / "modules"

# Authorization enforced at the service layer (session ownership), by a
# router-level dependency (SmartBoard admin gate), or platform-only routes.
SERVICE_OR_ROUTER_GATED = {
    "app/modules/sessions/router.py",
    "app/modules/smartboards/router.py",
    "app/modules/platform/router.py",
    # school-dev features carry their own authorization inside the service.
    "app/modules/idcard_platform/router.py",
    "app/modules/rfid/router.py",
}
# Self-service photo upload is intentionally available to any active user.
BARE_OK_PATHS = {"/photo/upload"}


def test_no_bare_authorize_on_mutation_routes():
    offenders = []
    for path in MODULES.rglob("*.py"):
        if "router" not in path.name:
            continue
        rel = str(path.relative_to(BACKEND)).replace("\\", "/")
        if rel in SERVICE_OR_ROUTER_GATED:
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        for n, line in enumerate(lines):
            if not re.match(r"@router\.(post|put|patch|delete)\b", line.strip()):
                continue
            # inspect this route's signature until the next decorator
            block = []
            for nxt in lines[n + 1 :]:
                if nxt.strip().startswith("@router."):
                    break
                block.append(nxt)
            deps = [b for b in block if "Depends(authorize(" in b]
            decorator = lines[n].strip()
            exempt = any(p in decorator for p in BARE_OK_PATHS)
            if deps and not exempt and not all("permissions=" in d for d in deps):
                offenders.append(f"{rel}:{n + 1}")
    assert not offenders, f"mutation routes with bare authorize(): {offenders}"


def test_staging_fallback_any_of_is_declared():
    """Some staging role matrices predate room/enrol/timetable/fee grants."""
    checks = {
        "app/modules/rooms/router.py": "CONFIG_UPDATE",
        "app/modules/enrollments/router.py": "STUDENT_CREATE",
        "app/modules/timetable/router.py": "COURSE_CREATE",
        "app/modules/timetable/version_router.py": "COURSE_CREATE",
        "app/modules/fees/router.py": "WORKFLOW_ADMIN",
    }
    for rel, fallback in checks.items():
        text = (BACKEND / rel).read_text(encoding="utf-8")
        assert f"Permission.{fallback}" in text, f"{rel} missing fallback {fallback}"
        assert "any_of=True" in text, f"{rel} missing any_of fallback"
