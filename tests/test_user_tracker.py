"""Run: python -m unittest"""
import unittest
from datetime import datetime, timedelta

from core.db import SQLiteDatabase
from modules.user_tracker import stats
from modules.user_tracker.store import TrackedUser, TrackerStore

SCHEMA = open('modules/user_tracker/schema.sql').read()


def fresh_store() -> TrackerStore:
    db = SQLiteDatabase(':memory:')
    db.apply_schema(SCHEMA)
    return TrackerStore(db)


def user(online, at, expires=None):
    return TrackedUser(5, online, at, expires, 'alice', 'Alice', None, None)


class StatsTest(unittest.TestCase):

    def test_intervals_clip_to_window(self):
        now = datetime.now().astimezone()
        h = [(True, now - timedelta(hours=2)), (False, now - timedelta(minutes=90)), (True, now - timedelta(minutes=60))]
        self.assertEqual(stats.online_intervals(h, now - timedelta(minutes=50), now),
                         [(now - timedelta(minutes=50), now)])
        total = sum((e - s).total_seconds() for s, e in stats.online_intervals(h, now - timedelta(hours=24), now))
        self.assertEqual(total, 30 * 60 + 60 * 60)

    def test_report_text(self):
        self.assertIn('No data yet', stats.report_text('@x', None, 24))
        self.assertEqual(stats.fmt_duration(5400), '1h 30m')


class StoreTest(unittest.TestCase):

    def test_tracked_list(self):
        s = fresh_store()
        s.track(5, '@alice')
        s.track(5, '@alice2')
        s.track(6, '@bob')
        s.untrack(6)
        self.assertEqual(s.tracked(), {5: '@alice2'})

    def test_record_and_summarize(self):
        s, now = fresh_store(), datetime.now().astimezone()
        t0 = now - timedelta(hours=2)
        s.record(user(True, t0, now + timedelta(minutes=5)))
        s.record(user(False, t0 + timedelta(minutes=30)))
        s.record(user(True, t0 + timedelta(minutes=60), now + timedelta(minutes=5)))
        self.assertEqual([on for on, _ in s.history(5)], [True, False, True])

        summary = stats.summarize(s.get(5), s.history(5), now, 24)
        self.assertTrue(summary['online_now'])
        self.assertEqual(len(summary['periods']), 2)
        self.assertAlmostEqual(summary['online_seconds'], 90 * 60, delta=5)

    def test_expired_online_is_recorded_as_offline_at_expiry(self):
        s, now = fresh_store(), datetime.now().astimezone()
        expired = now - timedelta(minutes=10)
        s.record(user(True, now - timedelta(minutes=30), expired))
        s.record(user(False, now))
        h = s.history(5)
        self.assertEqual([on for on, _ in h], [True, False])
        self.assertAlmostEqual((h[1][1] - expired).total_seconds(), 0, delta=1)


if __name__ == '__main__':
    unittest.main()
