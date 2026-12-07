import asyncio
import json
import os
import unittest
from datetime import datetime

os.environ.setdefault("DB_URL", "sqlite://")
os.environ.setdefault("SECRET_KEY", "test")
os.environ.setdefault("VAPID_PUBLIC_KEY", "test")
os.environ.setdefault("VAPID_PRIVATE_KEY", "test")
os.environ.setdefault("VAPID_EMAIL", "test@example.com")

from fastapi import FastAPI, HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.calendar_events import assign_training, create_event, create_weekly_events, delete_event, get_event, list_events, list_event_trainings, router, update_event
from app.core.deps import get_current_user
from app.db.base import Base
from app.db.session import get_db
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
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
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

    def test_weekly_events_are_independent_and_end_in_start_year(self):
        data = CalendarEventCreate(type="training", user_id=self.client.id, start_date="2026-12-08T23:15:00", end_date="2026-12-09T00:45:00")
        events = create_weekly_events(data, self.db, self.trainer)
        self.assertEqual([event.start_date for event in events], [datetime(2026, 12, day, 23, 15) for day in (8, 15, 22, 29)])
        self.assertEqual(events[-1].end_date, datetime(2026, 12, 30, 0, 45))
        self.assertEqual(len({event.id for event in events}), 4)
        self.assertTrue(all(event.trainer_id == self.trainer.id and event.first_name == "Anna" for event in events))
        delete_event(events[1].id, self.db, self.trainer)
        self.assertEqual(len(list_events(self.db)), 3)

    def test_weekly_events_include_december_31_and_preserve_end_date(self):
        data = CalendarEventCreate(type="absence", user_id=self.client.id, start_date="2026-12-24T23:00:00", end_date="2026-12-25T01:00:00")
        events = create_weekly_events(data, self.db, self.trainer)
        self.assertEqual([event.start_date for event in events], [datetime(2026, 12, 24, 23), datetime(2026, 12, 31, 23)])
        self.assertEqual(events[-1].end_date, datetime(2027, 1, 1, 1))

    def test_weekly_events_cover_leap_year(self):
        data = CalendarEventCreate(type="training", user_id=self.client.id, start_date="2028-01-04T10:00:00", end_date="2028-01-04T11:00:00")
        events = create_weekly_events(data, self.db, self.trainer)
        self.assertEqual(len(events), 52)
        self.assertEqual(events[-1].start_date, datetime(2028, 12, 26, 10))

    def test_weekly_events_roll_back_if_an_insert_fails(self):
        def fail_second_insert(mapper, connection, target):
            if target.start_date == datetime(2026, 12, 15, 10, 15):
                raise RuntimeError("insert failed")

        event.listen(CalendarEvent, "before_insert", fail_second_insert)
        try:
            with self.assertRaises(RuntimeError):
                create_weekly_events(self.data, self.db, self.trainer)
            self.db.rollback()
            self.assertEqual(self.db.query(CalendarEvent).count(), 0)
        finally:
            event.remove(CalendarEvent, "before_insert", fail_second_insert)

    def test_weekly_endpoint_returns_individual_events(self):
        app = FastAPI()
        app.include_router(router, prefix="/calendar-events")
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: self.trainer

        async def post(payload):
            messages = []
            body = json.dumps(payload).encode()

            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}

            async def send(message):
                messages.append(message)

            await app({
                "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                "method": "POST", "scheme": "http", "path": "/calendar-events/weekly",
                "raw_path": b"/calendar-events/weekly", "query_string": b"",
                "headers": [(b"content-type", b"application/json")],
                "client": ("test", 1234), "server": ("test", 80),
            }, receive, send)
            return messages[0]["status"], json.loads(messages[1]["body"])

        status, response = asyncio.run(post({
            "type": "training", "user_id": self.client.id,
            "start_date": "2026-12-08T10:15:00", "end_date": "2026-12-08T11:15:00",
        }))
        self.assertEqual(status, 201)
        self.assertEqual([item["start_date"][:10] for item in response], ["2026-12-08", "2026-12-15", "2026-12-22", "2026-12-29"])
        self.assertEqual(len({item["id"] for item in response}), 4)
        status, _ = asyncio.run(post({
            "type": "training", "user_id": self.client.id,
            "start_date": "2026-12-08T11:00:00", "end_date": "2026-12-08T10:00:00",
        }))
        self.assertEqual(status, 422)


if __name__ == "__main__":
    unittest.main()