import json
import os
import tempfile
import unittest

from whatsclaw.sessions import SessionStore


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class SessionStoreTimes(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sessions.json")
        self.clock = Clock()
        self.store = SessionStore(self.path, clock=self.clock)

    def tearDown(self):
        self.dir.cleanup()

    def test_put_records_when_a_session_was_used(self):
        self.store.put("work", "claude-cli", "id-1")
        self.assertEqual(self.store.used_at("work"), 1000.0)
        self.clock.now = 2000.0
        self.store.set_last("work")
        self.assertEqual(self.store.used_at("work"), 2000.0)

    def test_recent_puts_the_newest_first(self):
        for name, at in (("old", 100.0), ("new", 300.0), ("mid", 200.0)):
            self.clock.now = at
            self.store.put(name, "claude-cli", name + "-id")
        self.assertEqual(self.store.recent(), ["new", "mid", "old"])
        self.assertEqual(self.store.recent(2), ["new", "mid"])

    def test_sessions_from_before_times_were_kept_come_last_in_alphabetical_order(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"last": "main", "sessions": {"zeta": {"backend": "b", "id": "1"},
                                                    "alpha": {"backend": "b", "id": "2"}}}, f)
        self.assertIsNone(self.store.used_at("alpha"))
        self.store.put("fresh", "b", "3")
        self.assertEqual(self.store.recent(), ["fresh", "alpha", "zeta"])

    def test_a_bad_time_in_the_file_is_treated_as_unknown(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"sessions": {"a": {"backend": "b", "id": "1"}}, "used": {"a": "yesterday"}}, f)
        self.assertIsNone(self.store.used_at("a"))
        self.assertEqual(self.store.recent(), ["a"])

    def test_forget_removes_the_time(self):
        self.store.put("work", "claude-cli", "id-1")
        self.store.forget("work")
        self.assertIsNone(self.store.used_at("work"))
        self.assertEqual(self.store.recent(), [])

    def test_a_forked_session_keeps_fork_of_until_a_turn_succeeds(self):
        self.store.put("copy", "claude-cli", "new-id", fork_of="old-id")
        self.assertEqual(self.store.get("copy"), {"backend": "claude-cli", "id": "new-id", "fork_of": "old-id"})
        self.store.put("copy", "claude-cli", "new-id")  # what the router does after a reply
        self.assertEqual(self.store.get("copy"), {"backend": "claude-cli", "id": "new-id"})

    def test_a_plain_put_has_no_fork_of(self):
        self.store.put("work", "claude-cli", "id-1")
        self.assertNotIn("fork_of", self.store.get("work"))


if __name__ == "__main__":
    unittest.main()


class PendingSessions(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = SessionStore(os.path.join(self.dir.name, "sessions.json"), clock=Clock(500.0))

    def tearDown(self):
        self.dir.cleanup()

    def test_a_pending_session_is_remembered_but_is_not_a_session(self):
        self.store.set_pending("work", "id-1")
        self.assertEqual(self.store.pending("work"), {"id": "id-1", "at": 500.0})
        self.assertEqual(self.store.pending_names(), ["work"])
        self.assertIsNone(self.store.get("work"))
        self.assertEqual(self.store.names(), [])
        self.assertEqual(self.store.last, "main")

    def test_it_can_be_cleared_and_an_older_file_without_it_still_loads(self):
        self.store.set_pending("work", "id-1")
        self.store.clear_pending("work")
        self.assertIsNone(self.store.pending("work"))
        self.store.clear_pending("work")  # clearing nothing is fine
        with open(self.store.path, "w", encoding="utf-8") as f:
            json.dump({"last": "main", "sessions": {}}, f)
        self.assertIsNone(self.store.pending("work"))

    def test_forgetting_a_name_drops_its_pending_record(self):
        self.store.set_pending("work", "id-1")
        self.store.forget("work")
        self.assertEqual(self.store.pending_names(), [])
