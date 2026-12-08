from datetime import datetime
from typing import Literal

from pydantic import BaseModel, model_validator


class CalendarEventCreate(BaseModel):
    type: Literal["training", "absence"]
    start_date: datetime
    end_date: datetime
    person_id: int

    @model_validator(mode="after")
    def validate_dates(self):
        if self.start_date.utcoffset() is not None or self.end_date.utcoffset() is not None:
            raise ValueError("Daty muszą być podane jako lokalny czas bez strefy czasowej")
        if self.end_date <= self.start_date:
            raise ValueError("Koniec wydarzenia musi być późniejszy niż początek")
        return self


class CalendarEventOut(CalendarEventCreate):
    id: int
    trainer_id: int
    first_name: str | None = None
    last_name: str | None = None
    training_ids: list[int] = []


class CalendarTrainingAssignment(BaseModel):
    training_id: int
    assigned: bool = True


class CalendarTrainingOut(BaseModel):
    id: int
    training_date: datetime
    status: str
    calendar_event_id: int | None

    class Config:
        from_attributes = True