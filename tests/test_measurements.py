import os
import unittest
from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock

os.environ.setdefault("DB_URL", "sqlite://")
os.environ.setdefault("SECRET_KEY", "test")
os.environ.setdefault("VAPID_PUBLIC_KEY", "test")
os.environ.setdefault("VAPID_PRIVATE_KEY", "test")
os.environ.setdefault("VAPID_EMAIL", "test@example.com")

from fastapi import HTTPException

from app.api.routes.measurements import read_unassigned_measurements
from app.models.measurement import Measurement
from app.models.user import User
from app.schemas.measurement import MeasurementOut


class UnassignedMeasurementsTest(unittest.TestCase):
    def test_trainer_can_fetch_unassigned_measurements_without_person_profile(self):
        unassigned = Measurement(
            id=1,
            person_id=None,
            date=datetime(2026, 12, 10),
            weight=Decimal("75.0"),
            height=180,
        )
        db = MagicMock()
        query = db.query.return_value
        query.filter.return_value.order_by.return_value.all.return_value = [unassigned]

        result = read_unassigned_measurements(
            db=db,
            current_user=User(username="trainer", hashed_password="x", role="trainer"),
        )

        self.assertEqual(result, [unassigned])
        self.assertEqual(str(query.filter.call_args.args[0]), "measurements.person_id IS NULL")
        self.assertTrue(Measurement.__table__.c.person_id.nullable)
        self.assertIsNone(MeasurementOut.model_validate(result[0]).person_id)

    def test_non_trainer_cannot_fetch_unassigned_measurements(self):
        with self.assertRaises(HTTPException) as error:
            read_unassigned_measurements(
                db=MagicMock(),
                current_user=User(username="user", hashed_password="x", role="user"),
            )

        self.assertEqual(error.exception.status_code, 403)
