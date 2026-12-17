from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class TicketIn(BaseModel):
    external_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=5000)


class TicketCreated(BaseModel):
    ticket_id: int
    task_id: str
    status: str
    duplicate: bool = False


class TicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    external_id: str
    status: Literal["pending", "processing", "done", "failed"]
    category: str | None = None
    urgency: str | None = None
    summary: str | None = None
    order_id: str | None = None
    needs_human: bool | None = None
    draft_reply: str | None = None
    error: str | None = None
    attempts: int
    created_at: datetime
    processed_at: datetime | None = None


class SyncTicket(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
