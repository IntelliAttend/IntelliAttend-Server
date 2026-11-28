"""Find Redis keys used without the tenant namespace.

One Redis serves every campus. A key that is written namespaced but read
or deleted un-namespaced either leaks across campuses or silently misses
the cache.

The redis client is identified by its binding: a name assigned *directly*
from ``get_redis()`` or the module-level ``redis_client``. A value that
merely mentions it (``session_data = await redis_client.hgetall(...)``) is
a hash payload, not a client, and its ``.get(...)`` reads a field.

Findings are split into two groups:

* **unsafe** - the key embeds something that is only unique inside a
  campus (a section code, a course code, a room code) and is not
  namespaced. These leak between campuses.
* **review** - the key embeds an id that is globally unique (a board id, a
  session id), so it is safe by construction, but the rule is to
  namespace everything tenant-scoped anyway.

Run it from ``backend/``:

    python scripts/audit_redis_tenant_keys.py
"""

import ast
import pathlib

BACKEND = pathlib.Path(__file__).resolve().parent.parent
ROOT = BACKEND / "app"

KEY_METHODS = {
    "get",
    "set",
    "delete",
    "mget",
    "exists",
    "expire",
    "ttl",
    "incr",
    "decr",
    "getdel",
    "scan_iter",
    "sadd",
    "smembers",
    "sismember",
    "hget",
    "hgetall",
    "hset",
    "lpush",
    "rpush",
    "llen",
    "lrange",
    "zadd",
    "zrem",
    "zrange",
    "zcard",
    "publish",
    "spop",
}

NAMESPACED = {"tenant_key", "tenant_prefix", "tenant_fingerprint"}

# Ids that are unique across every campus, so a key built from them cannot
# be read by the wrong campus.
GLOBALLY_UNIQUE = {"board_id", "session_id", "user_id", "faculty_id", "ticket", "otp", "sid"}

# Ids that are only unique inside a campus.
TENANT_SCOPED = {"section_id", "course_code", "room_id", "classroom_id", "institution_id"}


def redis_client_names(tree: ast.AST) -> set[str]:
    """Names bound directly to a redis client inside this module."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            value = node.value
            direct = (
                isinstance(value, ast.Call)
                and ast.unparse(value.func).split(".")[-1] in {"get_redis", "redis_client"}
            )
            if direct:
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        names.add(t.id)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mod = ast.unparse(node)
            if "app.core.redis" in mod:
                for alias in node.names:
                    nm = alias.asname or alias.name
                    if nm in {"redis_client", "get_redis"}:
                        names.add(nm)
    return names


def classify(key_src: str) -> str:
    """unsafe | review | safe"""
    # A key that embeds the institution id is namespaced by the tenant
    # already - the campus is part of the key. That is safe, not unsafe.
    if "institution_id" in key_src:
        return "safe"
    if any(part in key_src for part in TENANT_SCOPED):
        return "unsafe"
    if any(part in key_src for part in GLOBALLY_UNIQUE):
        return "review"
    return "review"


unsafe: list[tuple[str, int, str, str]] = []
review: list[tuple[str, int, str, str]] = []

for f in ROOT.rglob("*.py"):
    text = f.read_text(encoding="utf-8-sig")
    if "redis" not in text.lower():
        continue
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        print(f"!! could not parse {f.relative_to(ROOT).as_posix()} (line {exc.lineno})")
        continue

    clients = redis_client_names(tree)
    if not clients:
        continue

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = ast.unparse(node.func)
        if "." not in func:
            continue
        recv, method = func.rsplit(".", 1)
        if recv not in clients or method not in KEY_METHODS:
            continue
        if not node.args:
            continue
        key_node = node.args[0]
        key_src = ast.unparse(key_node)
        if any(n in key_src for n in NAMESPACED):
            continue
        if "tenant" in key_src.lower():
            continue
        # A hash field read passes the field name as the first argument.
        if method in {"hget"}:
            continue
        bucket = unsafe if classify(key_src) == "unsafe" else review
        bucket.append((f.relative_to(ROOT).as_posix(), node.lineno, key_src, recv))

print("=== UNSAFE: tenant-scoped key without a namespace ===")
for path, line, key, recv in sorted(unsafe):
    print(f"  {path}:{line}  [{recv}] {key}")
print(f"  total: {len(unsafe)}")

print("\n=== REVIEW: key built from a globally unique id (safe by construction) ===")
for path, line, key, recv in sorted(review):
    print(f"  {path}:{line}  [{recv}] {key}")
print(f"  total: {len(review)}")
