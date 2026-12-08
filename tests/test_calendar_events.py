import asyncio
import json
import os
import unittest
from datetime import datetime
from unittest.mock import patch

os.environ.setdefault("DB_URL", "sqlite://")
os.environ.setdefault("SECRET_KEY", "test")
os.environ.setdefault("VAPID_PUBLIC_KEY", "test")
os.environ.setdefault("VAPID_PRIVATE_KEY", "test")
os.environ.setdefault("VAPID_EMAIL", "test@example.com")

from fastapi import FastAPI, HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable

from app.api.routes.calendar_events import assign_training, create_event, create_weekly_events, delete_event, get_event, list_events, list_event_trainings, router, update_event
from app.api.routes.trainings import create_new_training, router as trainings_router, update_existing_training
from app.core.deps import get_current_person, get_current_user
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
from app.services.training_service import get_trainings_for_client, get_trainings_for_trainer, update_training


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
        trainer_person = Person(id=101, user_id=self.trainer.id, first_name="Jan", last_name="Trener", gender="M")
        client_person = Person(id=102, user_id=self.client.id, first_name="Anna", last_name="Nowak", gender="K")
        self.client_person = client_person
        self.db.add_all([trainer_person, client_person])
        self.db.flush()
        self.training = Training(trainer_id=trainer_person.id, client_id=client_person.id, training_date=datetime(2026, 12, 8, 10))
        self.db.add(self.training)
        self.db.commit()
        self.data = CalendarEventCreate(type="training", person_id=self.client_person.id, start_date="2026-12-08T10:15:00", end_date="2026-12-08T11:15:00")

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_mysql_schema_generates_event_ids(self):
        ddl = str(CreateTable(CalendarEvent.__table__).compile(dialect=mysql.dialect()))
        self.assertRegex(ddl, r"\bid\s+INTEGER\s+NOT NULL\s+AUTO_INCREMENT\b")

    def test_training_lists_paginate_by_creation_time(self):
        self.training.created_at = datetime(2026, 12, 1, 10)
        self.training.training_date = datetime(2027, 1, 1, 10)
        newer = Training(trainer_id=self.training.trainer_id, client_id=self.training.client_id,
                         created_at=datetime(2026, 12, 2, 10), training_date=datetime(2026, 1, 1, 10))
        same_time = Training(trainer_id=self.training.trainer_id, client_id=self.training.client_id,
                             created_at=datetime(2026, 12, 2, 10), training_date=datetime(2026, 2, 1, 10))
        self.db.add_all([newer, same_time])
        self.db.commit()
        for get_list, person_id in ((get_trainings_for_trainer, self.training.trainer_id), (get_trainings_for_client, self.training.client_id)):
            self.assertEqual([item["id"] for item in get_list(self.db, person_id, offset=0, limit=2)], [same_time.id, newer.id])
            self.assertEqual([item["id"] for item in get_list(self.db, person_id, offset=2, limit=2)], [self.training.id])

    def test_create_training_for_event_validates_owner_and_client(self):
        event = create_event(self.data, self.db, self.trainer)
        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        client_person = self.db.query(Person).filter(Person.user_id == self.client.id).one()
        data = TrainingCreate(trainer_id=0, client_id=client_person.id, training_date=datetime(2026, 12, 8, 10), exercises=[])
        created = create_new_training(data, self.db, trainer_person, event.id)
        self.assertEqual(created.calendar_event_id, event.id)
        self.assertEqual(created.trainer_id, trainer_person.id)
        self.assertEqual(created.training_date, event.start_date)
        wrong_client = data.model_copy(update={"client_id": trainer_person.id})
        with self.assertRaises(HTTPException) as error:
            create_new_training(wrong_client, self.db, trainer_person, event.id)
        self.assertEqual(error.exception.status_code, 400)
        other_person = Person(user_id=self.other.id, first_name="Inny", last_name="Trener", gender="M")
        self.db.add(other_person)
        self.db.flush()
        with self.assertRaises(HTTPException) as error:
            create_new_training(data, self.db, other_person, event.id)
        self.assertEqual(error.exception.status_code, 403)

    def test_edit_training_event_assignment_and_legacy_updates(self):
        calendar_event = create_event(self.data, self.db, self.trainer)
        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        data = TrainingCreate(trainer_id=trainer_person.id, client_id=self.training.client_id,
                              training_date=datetime(2026, 1, 1), exercises=[], calendar_event_id=calendar_event.id)
        updated = update_existing_training(self.training.id, data, self.db, trainer_person)
        self.assertEqual(updated.calendar_event_id, calendar_event.id)
        self.assertEqual(updated.training_date, calendar_event.start_date)
        legacy_data = TrainingCreate(trainer_id=trainer_person.id, client_id=self.training.client_id,
                                     training_date=calendar_event.start_date, exercises=[])
        updated = update_existing_training(self.training.id, legacy_data, self.db, trainer_person)
        self.assertEqual(updated.calendar_event_id, calendar_event.id)
        detached = data.model_copy(update={"calendar_event_id": None})
        updated = update_existing_training(self.training.id, detached, self.db, trainer_person)
        self.assertIsNone(updated.calendar_event_id)

    def test_edit_training_switches_events(self):
        first_event = create_event(self.data, self.db, self.trainer)
        second_data = CalendarEventCreate(type="training", person_id=self.client_person.id,
                                          start_date="2026-12-15T12:30", end_date="2026-12-15T13:30")
        second_event = create_event(second_data, self.db, self.trainer)
        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        data = TrainingCreate(trainer_id=trainer_person.id, client_id=self.training.client_id,
                              training_date=datetime(2026, 1, 1), exercises=[], calendar_event_id=first_event.id)
        update_existing_training(self.training.id, data, self.db, trainer_person)
        changed = update_existing_training(self.training.id, data.model_copy(update={"calendar_event_id": second_event.id}), self.db, trainer_person)
        self.assertEqual(changed.calendar_event_id, second_event.id)
        self.assertEqual(changed.training_date, second_event.start_date)
        self.assertEqual(get_event(first_event.id, self.db).training_ids, [])
        self.assertEqual(get_event(second_event.id, self.db).training_ids, [self.training.id])

    def test_edit_training_endpoint_assigns_and_detaches_event(self):
        calendar_event = create_event(self.data, self.db, self.trainer)
        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        app = FastAPI()
        app.include_router(trainings_router, prefix="/trainings")
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_person] = lambda: trainer_person
        payload = {"trainer_id": trainer_person.id, "client_id": self.training.client_id,
                   "training_date": "2026-01-01T10:00:00", "exercises": [], "calendar_event_id": calendar_event.id}

        async def put():
            messages = []

            async def receive():
                return {"type": "http.request", "body": json.dumps(payload).encode(), "more_body": False}

            async def send(message):
                messages.append(message)

            path = f"/trainings/{self.training.id}"
            await app({
                "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                "method": "PUT", "scheme": "http", "path": path, "raw_path": path.encode(),
                "query_string": b"", "headers": [(b"content-type", b"application/json")],
                "client": ("test", 1234), "server": ("test", 80),
            }, receive, send)
            return messages[0]["status"], json.loads(messages[1]["body"])

        status, response = asyncio.run(put())
        self.assertEqual(status, 200)
        self.assertEqual(response["calendar_event_id"], calendar_event.id)
        self.assertEqual(response["training_date"], "2026-12-08T10:15:00")
        payload["calendar_event_id"] = None
        status, response = asyncio.run(put())
        self.assertEqual(status, 200)
        self.assertIsNone(response["calendar_event_id"])

    def test_edit_training_rejects_mismatched_event_and_owner(self):
        calendar_event = create_event(self.data, self.db, self.trainer)
        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        data = TrainingCreate(trainer_id=trainer_person.id, client_id=trainer_person.id,
                              training_date=datetime(2026, 1, 1), exercises=[], calendar_event_id=calendar_event.id)
        with self.assertRaises(HTTPException) as error:
            update_existing_training(self.training.id, data, self.db, trainer_person)
        self.assertEqual(error.exception.status_code, 400)
        other_person = Person(user_id=self.other.id, first_name="Inny", last_name="Trener", gender="M")
        self.db.add(other_person)
        self.db.flush()
        with self.assertRaises(HTTPException) as error:
            update_existing_training(self.training.id, data.model_copy(update={"calendar_event_id": None}), self.db, other_person)
        self.assertEqual(error.exception.status_code, 403)
        self.assertIsNone(self.training.calendar_event_id)

    def test_event_assignment_and_edit_update_training_date(self):
        calendar_event = create_event(self.data, self.db, self.trainer)
        assign_training(calendar_event.id, CalendarTrainingAssignment(training_id=self.training.id), self.db, self.trainer)
        self.db.refresh(self.training)
        self.assertEqual(self.training.training_date, calendar_event.start_date)
        updated_data = CalendarEventCreate(type="training", person_id=self.client_person.id,
                                           start_date="2026-12-10T12:30", end_date="2026-12-10T13:30")
        update_event(calendar_event.id, updated_data, self.db, self.trainer)
        self.db.refresh(self.training)
        self.assertEqual(self.training.training_date, datetime(2026, 12, 10, 12, 30))

    def test_create_training_for_event_rolls_back_on_exercise_failure(self):
        calendar_event = create_event(self.data, self.db, self.trainer)
        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        client_person = self.db.query(Person).filter(Person.user_id == self.client.id).one()
        data = TrainingCreate(trainer_id=0, client_id=client_person.id, training_date=datetime(2026, 12, 8, 10), exercises=[{"exercise_id": 1, "exercise_order": 0, "sets": []}])

        def fail_exercise(mapper, connection, target):
            raise RuntimeError("exercise insert failed")

        event.listen(TrainingExercise, "before_insert", fail_exercise)
        try:
            with self.assertRaises(RuntimeError):
                create_new_training(data, self.db, trainer_person, calendar_event.id)
            self.db.rollback()
            self.assertEqual(self.db.query(Training).filter(Training.calendar_event_id == calendar_event.id).count(), 0)
        finally:
            event.remove(TrainingExercise, "before_insert", fail_exercise)

    def test_create_training_for_event_resolves_new_and_existing_exercises(self):
        calendar_event = create_event(self.data, self.db, self.trainer)
        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        client_person = self.db.query(Person).filter(Person.user_id == self.client.id).one()
        existing = Exercise(exercise_name="Przysiad")
        self.db.add(existing)
        self.db.commit()
        data = TrainingCreate(trainer_id=0, client_id=client_person.id, training_date=datetime(2026, 12, 8, 10), exercises=[
            {"exercise_name": "przysiad", "exercise_order": 0, "sets": []},
            {"exercise_name": "Nowe ćwiczenie", "exercise_order": 1, "sets": []},
        ])
        with patch("app.services.training_service.send_push_notification_to_person"):
            created = create_new_training(data, self.db, trainer_person, calendar_event.id)
        self.assertEqual(created.exercises[0].exercise_id, existing.id)
        new_exercise = self.db.query(Exercise).filter(Exercise.exercise_name == "Nowe ćwiczenie").one()
        self.assertEqual(created.exercises[1].exercise_id, new_exercise.id)
        self.assertEqual(created.calendar_event_id, calendar_event.id)

    def test_create_training_without_event_resolves_exercise_name(self):
        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        client_person = self.db.query(Person).filter(Person.user_id == self.client.id).one()
        data = TrainingCreate(trainer_id=0, client_id=client_person.id, training_date=datetime(2026, 12, 8, 10), exercises=[
            {"exercise_name": "Nowe ćwiczenie", "exercise_order": 0, "sets": []},
        ])
        with patch("app.services.training_service.send_push_notification_to_person"):
            created = create_new_training(data, self.db, trainer_person)
        exercise = self.db.query(Exercise).filter(Exercise.exercise_name == "Nowe ćwiczenie").one()
        self.assertEqual(created.exercises[0].exercise_id, exercise.id)

    def test_create_training_rejects_missing_exercise_reference(self):
        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        client_person = self.db.query(Person).filter(Person.user_id == self.client.id).one()
        data = TrainingCreate(trainer_id=0, client_id=client_person.id, training_date=datetime(2026, 12, 8, 10), exercises=[
            {"exercise_order": 0, "sets": []},
        ])
        with self.assertRaises(HTTPException) as error:
            create_new_training(data, self.db, trainer_person)
        self.assertEqual(error.exception.status_code, 400)
        self.db.rollback()
        self.assertEqual(self.db.query(Training).count(), 1)

    def test_create_training_endpoint_accepts_event_query(self):
        calendar_event = create_event(self.data, self.db, self.trainer)
        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        client_person = self.db.query(Person).filter(Person.user_id == self.client.id).one()
        app = FastAPI()
        app.include_router(trainings_router, prefix="/trainings")
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_person] = lambda: trainer_person
        payload = {"trainer_id": 0, "client_id": client_person.id, "training_date": "2026-12-08T10:15:00", "exercises": [
            {"exercise_name": "Przysiad", "exercise_order": 0, "sets": []},
        ]}

        async def post():
            messages = []

            async def receive():
                return {"type": "http.request", "body": json.dumps(payload).encode(), "more_body": False}

            async def send(message):
                messages.append(message)

            await app({
                "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                "method": "POST", "scheme": "http", "path": "/trainings/", "raw_path": b"/trainings/",
                "query_string": f"calendar_event_id={calendar_event.id}".encode(),
                "headers": [(b"content-type", b"application/json")],
                "client": ("test", 1234), "server": ("test", 80),
            }, receive, send)
            return messages[0]["status"], json.loads(messages[1]["body"])

        with patch("app.services.training_service.send_push_notification_to_person"):
            status, response = asyncio.run(post())
        self.assertEqual(status, 200)
        self.assertEqual(response["calendar_event_id"], calendar_event.id)
        self.assertEqual(response["training_date"], "2026-12-08T10:15:00")
        exercise = self.db.query(Exercise).filter(Exercise.exercise_name == "Przysiad").one()
        self.assertEqual(response["exercises"][0]["exercise_id"], exercise.id)

    def test_create_assign_and_delete(self):
        event = create_event(self.data, self.db, self.trainer)
        self.assertEqual((event.first_name, event.last_name, event.trainer_id), ("Anna", "Nowak", self.trainer.id))
        self.assertEqual(event.person_id, self.client_person.id)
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

    def test_event_and_training_can_use_person_without_account(self):
        person = Person(first_name="Ola", last_name="Bez Konta", gender="K")
        self.db.add(person)
        self.db.flush()
        self.training.client_id = person.id
        data = self.data.model_copy(update={"person_id": person.id})
        calendar_event = create_event(data, self.db, self.trainer)
        self.assertEqual((calendar_event.person_id, calendar_event.first_name, calendar_event.trainer_id),
                         (person.id, "Ola", self.trainer.id))
        self.assertEqual(get_event(calendar_event.id, self.db).person_id, person.id)
        self.assertEqual([item.id for item in list_event_trainings(calendar_event.id, self.db, self.trainer)],
                         [self.training.id])
        assign_training(calendar_event.id, CalendarTrainingAssignment(training_id=self.training.id), self.db, self.trainer)
        self.assertEqual(list_events(self.db)[0].training_ids, [self.training.id])
        with self.assertRaises(HTTPException) as error:
            update_event(calendar_event.id, data.model_copy(update={"person_id": self.client_person.id}), self.db, self.trainer)
        self.assertEqual(error.exception.status_code, 409)

        trainer_person = self.db.query(Person).filter(Person.user_id == self.trainer.id).one()
        training_data = TrainingCreate(trainer_id=trainer_person.id, client_id=person.id,
                                       training_date=datetime(2026, 1, 1), exercises=[])
        created = create_new_training(training_data, self.db, trainer_person, calendar_event.id)
        self.assertEqual((created.client_id, created.calendar_event_id), (person.id, calendar_event.id))
        weekly_events = create_weekly_events(data, self.db, self.trainer)
        self.assertTrue(all(item.person_id == person.id and item.first_name == "Ola" for item in weekly_events))
        person.user_id = self.other.id
        self.db.commit()
        self.assertEqual(get_event(calendar_event.id, self.db).person_id, person.id)
        self.assertIn(self.training.id, [item.id for item in list_event_trainings(calendar_event.id, self.db, self.trainer)])

    def test_event_rejects_missing_person(self):
        for person_id in (self.client.id, 9999):
            for operation in (create_event, create_weekly_events):
                with self.subTest(person_id=person_id, operation=operation.__name__), self.assertRaises(HTTPException) as error:
                    operation(self.data.model_copy(update={"person_id": person_id}), self.db, self.trainer)
                self.assertEqual(error.exception.status_code, 404)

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
            CalendarEventCreate(type="training", person_id=self.client_person.id, start_date="2026-12-08T12:00", end_date="2026-12-08T11:00")
        with self.assertRaises(ValidationError):
            CalendarEventCreate(type="training", person_id=self.client_person.id, start_date="2026-12-08T10:00Z", end_date="2026-12-08T11:00Z")
        event = create_event(self.data.model_copy(update={"type": "absence"}), self.db, self.trainer)
        with self.assertRaises(HTTPException) as error:
            assign_training(event.id, CalendarTrainingAssignment(training_id=self.training.id), self.db, self.trainer)
        self.assertEqual(error.exception.status_code, 400)

    def test_weekly_events_are_independent_and_end_in_start_year(self):
        data = CalendarEventCreate(type="training", person_id=self.client_person.id, start_date="2026-12-08T23:15:00", end_date="2026-12-09T00:45:00")
        events = create_weekly_events(data, self.db, self.trainer)
        self.assertEqual([event.start_date for event in events], [datetime(2026, 12, day, 23, 15) for day in (8, 15, 22, 29)])
        self.assertEqual(events[-1].end_date, datetime(2026, 12, 30, 0, 45))
        self.assertEqual(len({event.id for event in events}), 4)
        self.assertTrue(all(event.trainer_id == self.trainer.id and event.first_name == "Anna" for event in events))
        delete_event(events[1].id, self.db, self.trainer)
        self.assertEqual(len(list_events(self.db)), 3)

    def test_weekly_events_include_december_31_and_preserve_end_date(self):
        data = CalendarEventCreate(type="absence", person_id=self.client_person.id, start_date="2026-12-24T23:00:00", end_date="2026-12-25T01:00:00")
        events = create_weekly_events(data, self.db, self.trainer)
        self.assertEqual([event.start_date for event in events], [datetime(2026, 12, 24, 23), datetime(2026, 12, 31, 23)])
        self.assertEqual(events[-1].end_date, datetime(2027, 1, 1, 1))

    def test_weekly_events_cover_leap_year(self):
        data = CalendarEventCreate(type="training", person_id=self.client_person.id, start_date="2028-01-04T10:00:00", end_date="2028-01-04T11:00:00")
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
            "type": "training", "person_id": self.client_person.id,
            "start_date": "2026-12-08T10:15:00", "end_date": "2026-12-08T11:15:00",
        }))
        self.assertEqual(status, 201)
        self.assertTrue(all(item["person_id"] == self.client_person.id and "user_id" not in item for item in response))
        self.assertEqual([item["start_date"][:10] for item in response], ["2026-12-08", "2026-12-15", "2026-12-22", "2026-12-29"])
        self.assertEqual(len({item["id"] for item in response}), 4)
        status, _ = asyncio.run(post({
            "type": "training", "person_id": self.client_person.id,
            "start_date": "2026-12-08T11:00:00", "end_date": "2026-12-08T10:00:00",
        }))
        self.assertEqual(status, 422)


if __name__ == "__main__":
    unittest.main()