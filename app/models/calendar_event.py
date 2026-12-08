from sqlalchemy import Column, DateTime, Enum, ForeignKey, Integer

from app.db.base import Base


class CalendarEvent(Base):
    __tablename__ = "calendar_events"

    id = Column(Integer, primary_key=True, index=True)
    type = Column(Enum("training", "absence", name="calendar_event_type"), nullable=False)
    start_date = Column(DateTime, nullable=False)
    end_date = Column(DateTime, nullable=False)
    person_id = Column(Integer, ForeignKey("persons.id"), nullable=False)
    trainer_id = Column(Integer, ForeignKey("users.id"), nullable=False)