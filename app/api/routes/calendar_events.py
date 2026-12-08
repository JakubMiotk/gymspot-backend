from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, aliased

from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.calendar_event import CalendarEvent
from app.models.person import Person
from app.models.training import Training
from app.models.user import User
from app.schemas.calendar_event import CalendarEventCreate, CalendarEventOut, CalendarTrainingAssignment, CalendarTrainingOut

router = APIRouter()


def _event_or_404(db: Session, event_id: int):
    event = db.query(CalendarEvent).filter(CalendarEvent.id == event_id).first()
    if event is None:
        raise HTTPException(status_code=404, detail="Nie znaleziono wydarzenia")
    return event


def _require_owner(event: CalendarEvent, user: User):
    if event.trainer_id != user.id:
        raise HTTPException(status_code=403, detail="Tylko autor może zmienić wydarzenie")


def _serialize_event(event: CalendarEvent, person: Person | None, training_ids: list[int]):
    return CalendarEventOut(
        id=event.id, type=event.type, start_date=event.start_date,
        end_date=event.end_date, person_id=event.person_id, trainer_id=event.trainer_id,
        first_name=person.first_name if person else None,
        last_name=person.last_name if person else None, training_ids=training_ids,
    )


def _event_output(db: Session, event: CalendarEvent):
    person = db.query(Person).filter(Person.id == event.person_id).first()
    training_ids = [row[0] for row in db.query(Training.id).filter(Training.calendar_event_id == event.id).all()]
    return _serialize_event(event, person, training_ids)


def _validate_person(db: Session, person_id: int):
    if not db.query(Person.id).filter(Person.id == person_id).first():
        raise HTTPException(status_code=404, detail="Nie znaleziono osoby")


@router.get("/", response_model=list[CalendarEventOut])
def list_events(db: Session = Depends(get_db)):
    events = (db.query(CalendarEvent, Person)
              .outerjoin(Person, Person.id == CalendarEvent.person_id)
              .order_by(CalendarEvent.start_date).all())
    training_ids = {}
    for training_id, event_id in db.query(Training.id, Training.calendar_event_id).filter(Training.calendar_event_id.isnot(None)).all():
        training_ids.setdefault(event_id, []).append(training_id)
    return [_serialize_event(event, person, training_ids.get(event.id, [])) for event, person in events]


@router.post("/", response_model=CalendarEventOut, status_code=201)
def create_event(data: CalendarEventCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _validate_person(db, data.person_id)
    event = CalendarEvent(**data.model_dump(), trainer_id=current_user.id)
    db.add(event)
    db.commit()
    db.refresh(event)
    return _event_output(db, event)


@router.post("/weekly", response_model=list[CalendarEventOut], status_code=201)
def create_weekly_events(data: CalendarEventCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _validate_person(db, data.person_id)
    year_end = date(data.start_date.year, 12, 31)
    count = (year_end - data.start_date.date()).days // 7 + 1
    events = [
        CalendarEvent(
            type=data.type,
            start_date=data.start_date + timedelta(weeks=week),
            end_date=data.end_date + timedelta(weeks=week),
            person_id=data.person_id,
            trainer_id=current_user.id,
        )
        for week in range(count)
    ]
    db.add_all(events)
    db.flush()
    person = db.query(Person).filter(Person.id == data.person_id).first()
    result = [_serialize_event(event, person, []) for event in events]
    db.commit()
    return result


@router.get("/{event_id}", response_model=CalendarEventOut)
def get_event(event_id: int, db: Session = Depends(get_db)):
    return _event_output(db, _event_or_404(db, event_id))


@router.put("/{event_id}", response_model=CalendarEventOut)
def update_event(event_id: int, data: CalendarEventCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    event = _event_or_404(db, event_id)
    _require_owner(event, current_user)
    _validate_person(db, data.person_id)
    if (data.type != event.type or data.person_id != event.person_id) and db.query(Training.id).filter(Training.calendar_event_id == event.id).first():
        raise HTTPException(status_code=409, detail="Najpierw odłącz przypisane plany treningowe")
    for key, value in data.model_dump().items():
        setattr(event, key, value)
    db.query(Training).filter(Training.calendar_event_id == event.id).update({Training.training_date: event.start_date}, synchronize_session=False)
    db.commit()
    db.refresh(event)
    return _event_output(db, event)


@router.delete("/{event_id}")
def delete_event(event_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    event = _event_or_404(db, event_id)
    _require_owner(event, current_user)
    db.query(Training).filter(Training.calendar_event_id == event.id).update({Training.calendar_event_id: None}, synchronize_session=False)
    db.delete(event)
    db.commit()
    return {"msg": "Wydarzenie zostało usunięte"}


@router.get("/{event_id}/trainings", response_model=list[CalendarTrainingOut])
def list_event_trainings(event_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    event = _event_or_404(db, event_id)
    _require_owner(event, current_user)
    trainer = aliased(Person)
    return (db.query(Training).join(trainer, Training.trainer_id == trainer.id)
            .filter(Training.client_id == event.person_id, trainer.user_id == event.trainer_id)
            .order_by(Training.training_date.desc()).all())


@router.patch("/{event_id}/trainings", response_model=CalendarEventOut)
def assign_training(event_id: int, data: CalendarTrainingAssignment, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    event = _event_or_404(db, event_id)
    _require_owner(event, current_user)
    if event.type != "training":
        raise HTTPException(status_code=400, detail="Plan można przypisać tylko do treningu")
    trainer = aliased(Person)
    training = (db.query(Training).join(trainer, Training.trainer_id == trainer.id)
                .filter(Training.id == data.training_id, Training.client_id == event.person_id,
                        trainer.user_id == event.trainer_id).first())
    if training is None:
        raise HTTPException(status_code=404, detail="Nie znaleziono pasującego planu treningowego")
    if data.assigned and training.calendar_event_id not in (None, event.id):
        raise HTTPException(status_code=409, detail="Plan jest już przypisany do innego wydarzenia")
    if not data.assigned and training.calendar_event_id != event.id:
        raise HTTPException(status_code=409, detail="Plan nie jest przypisany do tego wydarzenia")
    training.calendar_event_id = event.id if data.assigned else None
    if data.assigned:
        training.training_date = event.start_date
    db.commit()
    return _event_output(db, event)