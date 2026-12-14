"""SECURITY-008: staging/prod ports bind to loopback only."""

from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]


def test_staging_and_prod_ports_bind_loopback():
    for name in ("docker-compose.staging.yml", "docker-compose.prod.yml"):
        text = (BACKEND / name).read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("- ") and ":" in stripped and "127.0.0.1" not in stripped:
                # extra_hosts / volumes are fine; only port mappings matter
                if stripped.startswith('- "') and stripped[3].isdigit() or stripped.startswith('- "${'):
                    raise AssertionError(f"{name} exposes a port without loopback: {stripped}")
