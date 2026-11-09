"""Tenancy spine.

Isolation, entitlement, and variation stay in separate modules:

- context     -> who this request belongs to (TenantContext, fail-closed)
- entitlements-> what that tenant bought (Module / Plan catalog)
- repository  -> how reads/writes are forced through the tenant
- manifest    -> every route declares its tenant posture

Row-level security (Phase 3) is not enabled by importing this package.
"""

from app.core.tenancy.capabilities import (
    ALL_CAPABILITIES,
    CAPABILITY_MODULE,
    TEMPLATES,
    Capability,
    capabilities_for_modules,
    default_capabilities,
)
from app.core.tenancy.context import (
    TenantContext,
    clear_tenant_context,
    get_required_tenant,
    get_tenant_context,
    is_platform_level,
    platform_level,
    require_module,
    resolve_tenant_context,
    set_tenant_context,
)
from app.core.tenancy.entitlements import (
    Module,
    ModuleSpec,
    ModuleStatus,
    Plan,
    activate_plan,
    assert_module,
    effective_modules,
    validate_activation,
)
from app.core.tenancy.errors import (
    ModuleNotEnabledError,
    ModuleNotShippingError,
    TenantContextMissingError,
    TenantMismatchError,
    TenantSuspendedError,
    UnknownModuleError,
    UnknownPlanError,
    UnsatisfiedDependencyError,
)
from app.core.tenancy.manifest import (
    ROUTE_MANIFEST,
    RouteClass,
    RouteEntry,
    classify,
)
from app.core.tenancy.repository import (
    belongs_to_current_tenant,
    guard_fetch_or_none,
    scope_select,
    stamp_if_context,
    stamp_instance,
)

__all__ = [
    "ALL_CAPABILITIES",
    "CAPABILITY_MODULE",
    "ROUTE_MANIFEST",
    "Capability",
    "Module",
    "ModuleNotEnabledError",
    "ModuleNotShippingError",
    "ModuleSpec",
    "ModuleStatus",
    "Plan",
    "RouteClass",
    "RouteEntry",
    "TenantContext",
    "TenantContextMissingError",
    "TenantMismatchError",
    "TenantSuspendedError",
    "TEMPLATES",
    "UnknownModuleError",
    "UnknownPlanError",
    "UnsatisfiedDependencyError",
    "activate_plan",
    "assert_module",
    "belongs_to_current_tenant",
    "capabilities_for_modules",
    "classify",
    "clear_tenant_context",
    "default_capabilities",
    "effective_modules",
    "get_required_tenant",
    "get_tenant_context",
    "guard_fetch_or_none",
    "is_platform_level",
    "platform_level",
    "require_module",
    "resolve_tenant_context",
    "scope_select",
    "set_tenant_context",
    "stamp_if_context",
    "stamp_instance",
    "validate_activation",
]
