import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


class ShadowMode:
    """
    Utility for running new microservice logic in parallel with legacy monolith logic.
    Used for 'Strangler Fig' migration verification.
    """

    @staticmethod
    async def execute(
        name: str,
        primary_func: Callable[[], Any],
        shadow_func: Callable[[], Any],
        comparison_func: Callable[[Any, Any], bool] | None = None,
    ) -> Any:
        """
        Executes primary logic (monolith) and shadow logic (microservice) in parallel.
        Returns the result of the primary logic.
        """
        start_time = time.time()

        # Run both in parallel
        # We wrap shadow_func to catch any errors so it doesn't affect primary
        async def safe_shadow():
            try:
                shadow_start = time.time()
                res = await shadow_func()
                shadow_duration = (time.time() - shadow_start) * 1000
                return res, shadow_duration, None
            except Exception as e:
                return None, 0, e

        # Execute
        primary_task = asyncio.create_task(primary_func())
        shadow_task = asyncio.create_task(safe_shadow())

        # Wait for primary to finish first (critical path)
        primary_result = await primary_task
        primary_duration = (time.time() - start_time) * 1000

        # Process shadow result asynchronously after primary is done
        async def process_comparison():
            shadow_result, shadow_duration, shadow_error = await shadow_task

            if shadow_error:
                logger.error(
                    "Shadow execution '%s' failed: %s",
                    name,
                    str(shadow_error),
                    extra={"shadow_name": name, "error": str(shadow_error)},
                )
                return

            # Compare results
            is_match = True
            if comparison_func:
                is_match = comparison_func(primary_result, shadow_result)
            else:
                # Default equality check
                is_match = primary_result == shadow_result

            # Log metrics and discrepancies
            log_data = {
                "shadow_name": name,
                "primary_duration_ms": primary_duration,
                "shadow_duration_ms": shadow_duration,
                "is_match": is_match,
            }

            if not is_match:
                logger.warning(
                    "Shadow mismatch detected in '%s'!",
                    name,
                    extra={
                        **log_data,
                        "primary_val": str(primary_result),
                        "shadow_val": str(shadow_result),
                    },
                )
            else:
                logger.info("Shadow execution '%s' successful (Match)", name, extra=log_data)

        # We don't await process_comparison to keep the primary path fast
        asyncio.create_task(process_comparison())

        return primary_result
