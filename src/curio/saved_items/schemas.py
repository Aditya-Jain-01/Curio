from pydantic import BaseModel


class SavedItemResponse(BaseModel):
    saved_item_id: str
    original_filename: str
    note: str | None
