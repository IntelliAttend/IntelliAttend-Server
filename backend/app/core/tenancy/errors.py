"""Tenancy failures. Each one maps to a distinct client response (MULTITENANCY.md D7)."""


class TenancyError(Exception):
    code: str = "TENANCY_ERROR"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UnknownModuleError(TenancyError):
    """A module code that is not in the catalog shipped with this deploy."""

    code = "UNKNOWN_MODULE"


class UnknownPlanError(TenancyError):
    """A plan code that is not one of the three commercial presets."""

    code = "UNKNOWN_PLAN"


class ModuleNotEnabledError(TenancyError):
    """The tenant's token is valid and the resource is not disclosed. D7."""

    code = "MODULE_NOT_ENABLED"

    def __init__(self, module_code: str) -> None:
        self.module_code = module_code
        super().__init__(f"module {module_code} is not enabled for this tenant")


class ModuleReadOnlyError(TenancyError):
    """A downgraded module can be read but not mutated."""

    code = "MODULE_READ_ONLY"

    def __init__(self, module_code: str) -> None:
        self.module_code = module_code
        super().__init__(f"module {module_code} is read-only for this tenant")


class ModuleDisabledError(TenancyError):
    """The module is disabled; no read or write is permitted."""

    code = "MODULE_DISABLED"

    def __init__(self, module_code: str) -> None:
        self.module_code = module_code
        super().__init__(f"module {module_code} is disabled for this tenant")


class ModuleNotShippingError(TenancyError):
    """The catalog reserves the slot. Routes do not exist yet, so it cannot be sold as live."""

    code = "MODULE_NOT_SHIPPING"

    def __init__(self, module_code: str) -> None:
        self.module_code = module_code
        super().__init__(f"module {module_code} is reserved and has no routes in this deploy")


class UnsatisfiedDependencyError(TenancyError):
    """An add-on was requested without the module it is built on."""

    code = "MODULE_DEPENDENCY"

    def __init__(self, module_code: str, missing: str) -> None:
        self.module_code = module_code
        self.missing = missing
        super().__init__(f"module {module_code} requires {missing}")


# ── Request-context failures (MULTITENANCY.md D7) ──────────────────────────


class TenantContextMissingError(TenancyError):
    """A tenant-scoped operation ran with no TenantContext. Fail closed."""

    code = "TENANT_CONTEXT_MISSING"


class TenantMismatchError(TenancyError):
    """Token tenant, user row, and request tenant disagree. Fail closed."""

    code = "TENANT_MISMATCH"


class TenantSuspendedError(TenancyError):
    """The institution is not active (suspended / archived)."""

    code = "TENANT_SUSPENDED"
