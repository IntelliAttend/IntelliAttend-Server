from pydantic import BaseModel


class BoardHydrateResponse(BaseModel):
    profile: dict
    schedule: dict[str, list[dict]]
    schedule_list: list[dict]
    rosters: dict[str, list[dict]]
    slot_definitions: dict = {}
    manifest_hash: str
    manifest_version: int = 1
    current_server_time: str
    timezone: str = "Asia/Kolkata"
