import asyncio
import logging

logger = logging.getLogger(__name__)


class SessionReminderService:

    @classmethod
    async def start(cls):
        logger.info("SessionReminderService stub — no reminders configured yet")
