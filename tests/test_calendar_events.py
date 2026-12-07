import os
import unittest
from datetime import datetime

os.environ.setdefault("DB_URL", "sqlite://")
os.environ.setdefault("SECRET_KEY", "test")
os.environ.setdefault("VAPID_PUBLIC_KEY", "test")
os.environ.setdefault("VAPID_PRIVATE_KEY", "test")
os.environ.setdefault("VAPID_EMAIL", "test@example.com")

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes.calendar_events import assign_training, create_event, delete_event, get_event, list_events, list_event_trainings, update_event
from app.db.base import Base
from app.models.calendar_event import CalendarEvent
from app.models.documentation import Documentation
from app.models.exercise import Exercise
from app.models.exercise_set import ExerciseSet
from app.models.person import Person
from app.models.training import Training
from app.models.training_exercise import TrainingExercise
from app.models.user import User
from app.schemas.calendar_event import CalendarEventCreate, CalendarTrainingAssignment
from app.schemas.training import TrainingCreate
from app.services.training_service import update_training


class CalendarEventsTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine, tables=[User.__table__, Person.__table__, CalendarEvent.__table__, Training.__table__, Documentation.__table__, Exercise.__table__, TrainingExercise.__table__, ExerciseSet.__table__])
        self.db = sessionmaker(bind=self.engine)()
        self.trainer = User(username="trainer", hashed_password="x", role="trainer")
        self.client = User(username="client", hashed_password="x", role="user")
        self.other = User(username="other", hashed_password="x", role="trainer")
        self.db.add_all([self.trainer, self.client, self.other])
        self.db.flush()
        trainer_person = Person(user_id=self.trainer.id, first_name="Jan", last_name="Trener", gender="M")
        client_person = Person(user_id=self.client.id, first_name="Anna", last_name="Nowak", gender="K")
        self.db.add_all([trainer_person, client_person])
        self.db.flush()
        self.training = Training(trainer_id=trainer_person.id, client_id=client_person.id, training_date=datetime(2026, 12, 8, 10))
        self.db.add(self.training)
        self.db.commit()
        self.data = CalendarEventCreate(type="training", user_id=self.client.id, start_date="2026-12-08T10:15:00", end_date="2026-12-08T11:15:00")

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_create_assign_and_delete(self):
        event = create_event(self.data, self.db, self.trainer)
        self.assertEqual((event.first_name, event.last_name, event.trainer_id), ("Anna", "Nowak", self.trainer.id))
        self.assertEqual(get_event(event.id, self.db).training_ids, [])
        self.assertEqual([item.id for item in list_event_trainings(event.id, self.db, self.trainer)], [self.training.id])
        updated = assign_training(event.id, CalendarTrainingAssignment(training_id=self.training.id), self.db, self.trainer)
        self.assertEqual(updated.training_ids, [self.training.id])
        self.assertEqual(self.training.calendar_event_id, event.id)
        self.assertEqual([(item.first_name, item.training_ids) for item in list_events(self.db)], [("Anna", [self.training.id])])
        with self.assertRaises(ValueError):
            update_training(self.db, self.training.id, TrainingCreate(trainer_id=self.training.trainer_id, client_id=999, training_date=self.training.training_date, exercises=[]))
        with self.assertRaises(HTTPException) as error:
            update_event(event.id, self.data.model_copy(update={"type": "absence"}), self.db, self.trainer)
        self.assertEqual(error.exception.status_code, 409)
        delete_event(event.id, self.db, self.trainer)
        self.db.refresh(self.training)
        self.assertIsNone(self.training.calendar_event_id)

    def test_owner_conflicts_and_unassign(self):
        event = create_event(self.data, self.db, self.trainer)
        other_event = create_event(self.data, self.db, self.trainer)
        with self.assertRaises(HTTPException) as error:
            delete_event(event.id, self.db, self.other)
        self.assertEqual(error.exception.status_code, 403)
        assign_training(event.id, CalendarTrainingAssignment(training_id=self.training.id), self.db, self.trainer)
        with self.assertRaises(HTTPException) as error:
            assign_training(other_event.id, CalendarTrainingAssignment(training_id=self.training.id), self.db, self.trainer)
        self.assertEqual(error.exception.status_code, 409)
        assign_training(event.id, CalendarTrainingAssignment(training_id=self.training.id, assigned=False), self.db, self.trainer)
        self.assertIsNone(self.training.calendar_event_id)

    def test_invalid_dates_and_absence(self):
        with self.assertRaises(ValidationError):
            CalendarEventCreate(type="training", user_id=self.client.id, start_date="2026-12-08T12:00", end_date="2026-12-08T11:00")
        with self.assertRaises(ValidationError):
            CalendarEventCreate(type="training", user_id=self.client.id, start_date="2026-12-08T10:00Z", end_date="2026-12-08T11:00Z")
        event = create_event(self.data.model_copy(update={"type": "absence"}), self.db, self.trainer)
        with self.assertRaises(HTTPException) as error:
            assign_training(event.id, CalendarTrainingAssignment(training_id=self.training.id), self.db, self.trainer)
        self.assertEqual(error.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()