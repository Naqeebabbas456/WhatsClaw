import threading
import unittest

from whatsclaw import hub as H


class HubTests(unittest.TestCase):
    def test_events_are_numbered_and_kept_in_order(self):
        h = H.Hub()
        a = h.publish("message", "phone", "hi", "work")
        b = h.publish("reply", "agent", "hello", "work")
        self.assertEqual((a.seq, b.seq), (1, 2))
        self.assertEqual([e.text for e in h.recent()], ["hi", "hello"])
        self.assertEqual(a.as_dict()["source"], "phone")

    def test_a_subscriber_gets_the_backlog_then_live_events(self):
        h = H.Hub()
        for i in range(5):
            h.publish("message", "phone", f"old {i}")
        sub = h.subscribe(replay=3)
        self.assertEqual([sub.get().text for _ in range(3)], ["old 2", "old 3", "old 4"])
        self.assertIsNone(sub.get())
        h.publish("reply", "agent", "new")
        self.assertEqual(sub.get().text, "new")

    def test_replay_zero_starts_empty(self):
        h = H.Hub()
        h.publish("message", "phone", "old")
        self.assertIsNone(h.subscribe(replay=0).get())

    def test_every_subscriber_sees_every_event(self):
        h = H.Hub()
        a, b = h.subscribe(0), h.subscribe(0)
        h.publish("tool", "agent", "ls")
        self.assertEqual((a.get().text, b.get().text), ("ls", "ls"))
        self.assertEqual(h.listeners, 2)

    def test_closing_one_subscriber_leaves_the_other(self):
        h = H.Hub()
        a, b = h.subscribe(0), h.subscribe(0)
        a.close()
        self.assertTrue(a.closed)
        self.assertEqual(h.listeners, 1)
        h.publish("notice", "system", "x")
        self.assertEqual(b.get().text, "x")
        self.assertIsNone(a.get())

    def test_the_backlog_is_capped(self):
        h = H.Hub(backlog=3)
        for i in range(10):
            h.publish("message", "phone", str(i))
        self.assertEqual([e.text for e in h.recent(10)], ["7", "8", "9"])

    def test_long_text_is_cut_and_says_so(self):
        h = H.Hub()
        e = h.publish("tool", "agent", "x" * (H.MAX_TEXT + 500))
        self.assertTrue(e.text.startswith("x" * H.MAX_TEXT))
        self.assertIn("500 more characters", e.text)

    def test_none_and_numbers_do_not_break_publish(self):
        h = H.Hub()
        self.assertEqual(h.publish("notice", "system", None).text, "")
        self.assertEqual(h.publish("notice", "system", 42, session=None).session, "")

    def test_a_subscriber_that_never_reads_is_dropped_not_waited_for(self):
        h = H.Hub(backlog=5)
        slow, fast = h.subscribe(0), h.subscribe(0)
        for i in range(H.QUEUE_SIZE + 5):
            h.publish("tool", "agent", str(i))
            fast.get()  # keeps up
        self.assertTrue(slow.dropped)
        self.assertTrue(slow.closed)
        self.assertEqual(h.listeners, 1)
        self.assertFalse(fast.closed)

    def test_close_all_says_goodbye_and_closes_everyone(self):
        h = H.Hub()
        a = h.subscribe(0)
        h.close_all("WhatsClaw stopped")
        self.assertEqual(a.get().text, "WhatsClaw stopped")
        self.assertTrue(a.closed)
        self.assertEqual(h.listeners, 0)

    def test_blocking_get_wakes_when_an_event_arrives(self):
        h = H.Hub()
        sub = h.subscribe(0)
        threading.Timer(0.05, lambda: h.publish("reply", "agent", "late")).start()
        self.assertEqual(sub.get(timeout=2).text, "late")

    def test_many_threads_publishing_keep_unique_numbers(self):
        h = H.Hub(backlog=1000)
        sub = h.subscribe(0)
        threads = [threading.Thread(target=lambda: [h.publish("tool", "agent", "x") for _ in range(50)]) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        seqs = []
        while True:
            e = sub.get()
            if e is None:
                break
            seqs.append(e.seq)
        self.assertEqual(sorted(seqs), list(range(1, 401)))


if __name__ == "__main__":
    unittest.main()
