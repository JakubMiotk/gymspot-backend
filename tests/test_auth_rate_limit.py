import os
import unittest
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DB_URL", "sqlite://")
os.environ.setdefault("SECRET_KEY", "test")
os.environ.setdefault("VAPID_PUBLIC_KEY", "test")
os.environ.setdefault("VAPID_PRIVATE_KEY", "test")
os.environ.setdefault("VAPID_EMAIL", "test@example.com")

from app.api.routes.auth import (
    FAILED_LOGIN_LIMIT,
    _failed_logins,
    _get_failed_login_retry_after,
    _login_lock,
    _register_failed_login,
)


class FailedLoginRateLimitTest(unittest.TestCase):
    def setUp(self):
        self.username = "test-user"
        with _login_lock:
            _failed_logins.pop(self.username, None)

    def tearDown(self):
        with _login_lock:
            _failed_logins.pop(self.username, None)

    def test_limit_applies_after_three_failed_attempts_within_one_minute(self):
        for _ in range(FAILED_LOGIN_LIMIT - 1):
            _register_failed_login(self.username)
            self.assertIsNone(_get_failed_login_retry_after(self.username))

        _register_failed_login(self.username)
        self.assertGreater(_get_failed_login_retry_after(self.username), 0)

    def test_attempts_older_than_one_minute_do_not_count(self):
        old_attempt = datetime.now(timezone.utc) - timedelta(minutes=2)
        with _login_lock:
            _failed_logins[self.username] = [old_attempt] * FAILED_LOGIN_LIMIT

        self.assertIsNone(_get_failed_login_retry_after(self.username))


if __name__ == "__main__":
    unittest.main()
