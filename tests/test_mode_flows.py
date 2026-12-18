import json
import os
import shutil
import tempfile
import unittest

from tests.test_bot import FakeClient, msg, upd
from tests.test_stream_bot import FakeBackend, wait_for
from whatsclaw.approvals import Audit, Broker, Gatekeeper, Policy
from whatsclaw.bot import Bot
from whatsclaw.router import AUTO_OFF, DANGER_LOCKED, Router
from whatsclaw.sessions import SessionStore
from whatsclaw.state import State


class Flow(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.now = [1000.0]
        self.danger_ok = [False]
        self.changes = {"stream": [], "auto": []}
        self.backend = FakeBackend()
        self.client = FakeClient()
        self.n = 0
        self.bot = None

    def tearDown(self):
        if self.bot is not None:
            if self.bot.gate:
                self.bot.gate.broker.cancel()
            wait_for(lambda: self.bot.active is None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def router(self, **kw):
        opts = dict(stream_enabled=True, stream_locked=False, auto_enabled=False, auto_locked=False, agent_name="dev",
                    on_stream_change=self.changes["stream"].append, on_auto_change=self.changes["auto"].append,
                    dangerous_allowed=lambda: self.danger_ok[0], clock=lambda: self.now[0], danger_minutes=30,
                    deny_rules=["Bash(sudo *)"])
        opts.update(kw)
        self.r = Router(SessionStore(os.path.join(self.dir, "s.json")), self.backend, os.path.join(self.dir, "ws"), **opts)
        return self.r

    def make_bot(self, show_tools=False, **kw):
        r = self.router(**kw)
        gate = Gatekeeper(Policy(), Broker(timeout=5), Audit(os.path.join(self.dir, "audit.log")))
        self.bot = Bot(self.client, r, State(os.path.join(self.dir, "st.json")), os.path.join(self.dir, "stage"),
                       max_age=900, now=lambda: 1010, typing_every=3600, gate=gate, progress_every=60,
                       show_tools=show_tools)
        return self.bot

    def say(self, text):
        self.n += 1
        self.bot.process(upd(msg(f"m{self.n}", text)))

    def has(self, needle):
        return any(needle in t for _, t in self.client.sent)

    def audit(self):
        with open(os.path.join(self.dir, "audit.log"), encoding="utf-8") as f:
            return [json.loads(x) for x in f]


class DangerLockTests(Flow):
    def test_locked_message_gives_the_terminal_command(self):
        r = self.router()
        reply = r.handle("+danger")
        self.assertEqual(reply.text, DANGER_LOCKED.format(agent="dev"))
        self.assertIn("whatsclaw allow-dangerous dev", reply.text)
        self.assertIn("can't run this command for you", reply.text)
        self.assertEqual(r.store.mode("main"), "chat")  # nothing changed
        self.assertFalse(r.wants_stream("+danger"))

    def test_no_way_to_say_it_in_chat_unlocks_it(self):
        r = self.router()
        for text in ("+danger", "@w +dangerous go", "!mode w danger", "!mode danger", "+DANGER", "yes", "i understand"):
            r.handle(text)
            self.assertEqual(r.store.mode("w"), "chat", text)
            self.assertNotEqual(r.store.mode("main"), "danger", text)

    def test_unlocked_it_works_for_any_session(self):
        self.danger_ok[0] = True
        r = self.router()
        reply = r.handle("@w +danger")
        self.assertIn("DANGEROUS mode is on for @w for 30 minutes", reply.text)
        self.assertEqual(r.mode_of("w"), "danger")
        self.assertEqual(r.handle("@x +danger").text.count("DANGEROUS"), 1)
        self.assertEqual(r.mode_of("x"), "danger")

    def test_it_expires_after_the_configured_time(self):
        self.danger_ok[0] = True
        r = self.router(danger_minutes=10)
        r.handle("@w +danger")
        self.now[0] += 599
        self.assertEqual(r.mode_of("w"), "danger")
        self.now[0] += 2
        self.assertEqual(r.mode_of("w"), "default")

    def test_revoking_in_the_terminal_downgrades_running_sessions(self):
        self.danger_ok[0] = True
        r = self.router()
        r.handle("@w +danger")
        self.danger_ok[0] = False  # `whatsclaw disallow-dangerous`
        self.assertEqual(r.mode_of("w"), "default")
        self.assertFalse(r.wants_stream("@w hello") and r.mode_of("w") == "danger")

    def test_dangerous_replies_carry_a_banner_and_ask_for_nothing(self):
        self.danger_ok[0] = True
        self.make_bot()
        self.say("@w +danger fix it")
        self.assertTrue(wait_for(lambda: self.has("[@w ⚠ DANGER]\n\nran it without asking")))
        self.assertFalse(self.has("wants to:"))
        kw = self.backend.last_kw
        self.assertEqual(kw["mode"], "danger")
        self.assertEqual(kw["deny_rules"], ["Bash(sudo *)"])  # the guard rails travel with every dangerous turn

    def test_unlocked_state_survives_a_plain_message(self):
        self.danger_ok[0] = True
        r = self.router()
        r.handle("@w +danger")
        self.assertEqual(r.mode_of("w"), "danger")
        self.assertTrue(r.wants_stream("keep going"))  # same session, no flag needed


class AutoTests(Flow):
    def test_locked_by_config(self):
        r = self.router(auto_locked=True)
        self.assertEqual(r.handle("+auto").text, AUTO_OFF)
        self.assertEqual(r.handle("yes").text.startswith("["), True)  # a plain yes is just chat

    def test_asks_a_stronger_question_then_enables(self):
        r = self.router()
        prompt = r.handle("@w +auto").text
        self.assertIn("WITHOUT asking you", prompt)
        self.assertFalse(r.auto_enabled)
        reply = r.handle("yes")
        self.assertTrue(r.auto_enabled)
        self.assertEqual(self.changes["auto"], [True])
        self.assertIn("Auto mode is on for @w", reply.text)
        self.assertEqual(r.mode_of("w"), "auto")

    def test_no_keeps_it_off(self):
        r = self.router()
        r.handle("+auto")
        self.assertEqual(r.handle("no").text, "OK, auto mode stays off.")
        self.assertFalse(r.auto_enabled)

    def test_enabling_auto_also_enables_approval_modes(self):
        r = self.router(stream_enabled=False)
        r.handle("+auto")
        r.handle("yes")
        self.assertTrue(r.stream_enabled)
        self.assertEqual(self.changes["stream"], [True])

    def test_disable_turns_off_every_tool_mode(self):
        r = self.router(auto_enabled=True)
        r.handle("@w +auto")
        r.handle("!stream disable")
        self.assertFalse(r.stream_enabled or r.auto_enabled)
        self.assertEqual(r.mode_of("w"), "chat")

    def test_tool_lines_stay_out_of_the_chat_unless_asked_for(self):
        self.make_bot(auto_enabled=True)  # the default: the user only sees the answer
        self.say("@w +auto run the tests")
        self.assertTrue(wait_for(lambda: self.has("[@w · auto]\n\nran it without asking")))
        self.assertFalse(self.has("\U0001F527"))
        self.assertEqual(self.audit()[-1]["action"], "npm test")  # still written to audit.log

    def test_auto_is_listed_and_logged(self):
        self.make_bot(auto_enabled=True, show_tools=True)
        self.say("@w +auto run the tests")
        self.assertTrue(wait_for(lambda: self.has("[@w · auto]\n\nran it without asking")))
        self.assertTrue(self.has("\U0001F527 npm test"))  # every command is shown, with the answer after it
        self.assertEqual(self.audit()[-1]["outcome"], "ran (auto mode)")
        self.assertEqual(self.audit()[-1]["action"], "npm test")


class EditsTests(Flow):
    def test_edits_is_visible_and_needs_only_the_stream_unlock(self):
        self.make_bot()
        self.say("@w +edits fix it")
        self.assertTrue(wait_for(lambda: self.has("[@w · edits]\n\nran it without asking")))
        self.assertEqual(self.audit()[-1]["outcome"], "ran (edits mode)")


class PlanTests(Flow):
    def test_plan_then_yes_runs_it_in_the_previous_mode(self):
        self.make_bot()
        self.say("@w +default")
        self.assertTrue(wait_for(lambda: self.has("Stream mode is on for @w")))
        self.say("@w +plan add a login page")
        self.assertTrue(wait_for(lambda: self.has("Step 1: do the thing")))
        self.assertTrue(self.has("Nothing has run. Reply yes to carry out this plan (then @w goes back to default mode)"))
        self.assertEqual(self.backend.last_kw["mode"], "plan")
        self.assertFalse(self.has("wants to:"))
        self.say("yes")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))  # now it is a normal approval-mode task
        self.assertEqual(self.backend.calls[-1], ("stream", "The plan is approved. Carry it out now."))
        self.assertEqual(self.backend.last_kw["mode"], "default")
        self.assertEqual(self.bot.router.store.mode("w"), "default")
        self.say("yes")  # approve the command
        self.assertTrue(wait_for(lambda: self.has("[@w]\n\nran it")))

    def test_plan_from_chat_returns_to_approval_mode(self):
        self.make_bot()
        self.say("@w +plan something")
        self.assertTrue(wait_for(lambda: self.has("Step 1")))
        self.say("go")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        self.assertEqual(self.backend.last_kw["mode"], "default")

    def test_plan_from_auto_returns_to_auto(self):
        self.make_bot(auto_enabled=True)
        self.say("@w +auto")
        self.assertTrue(wait_for(lambda: self.bot.router.store.mode("w") == "auto"))
        self.say("@w +plan x")
        self.assertTrue(wait_for(lambda: self.has("Step 1")))
        self.say("yes")
        self.assertTrue(wait_for(lambda: self.has("ran it without asking")))
        self.assertEqual(self.backend.last_kw["mode"], "auto")

    def test_no_keeps_planning_and_feedback_revises(self):
        self.make_bot()
        self.say("@w +plan x")
        self.assertTrue(wait_for(lambda: self.has("Step 1")))
        self.say("no")
        self.assertTrue(wait_for(lambda: self.has("stays in plan mode")))
        self.assertEqual(self.bot.router.store.mode("w"), "plan")
        self.say("make it shorter")  # not a yes/no: feedback, so another plan
        self.assertTrue(wait_for(lambda: sum("Nothing has run" in t for _, t in self.client.sent) == 2))
        self.assertEqual(self.backend.calls[-1], ("stream", "make it shorter"))
        self.assertEqual(self.backend.last_kw["mode"], "plan")

    def test_a_yes_with_no_plan_waiting_is_just_chat(self):
        r = self.router()
        self.assertFalse(r.wants_stream("yes"))

    def test_a_stale_plan_is_forgotten(self):
        r = self.router()
        r._plan = ("w", self.now[0] + 10)
        self.now[0] += 11
        self.assertFalse(r.wants_stream("yes"))

    def test_plan_that_should_return_to_danger_falls_back_if_it_was_revoked(self):
        self.danger_ok[0] = True
        self.make_bot()
        self.say("@w +danger")
        self.assertTrue(wait_for(lambda: self.has("DANGEROUS mode is on for @w")))
        self.say("@w +plan x")
        self.assertTrue(wait_for(lambda: self.has("goes back to danger mode")))
        self.danger_ok[0] = False  # whatsclaw disallow-dangerous, while the plan was waiting
        self.say("yes")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))  # carried out in approval mode, asking you
        self.assertEqual(self.backend.last_kw["mode"], "default")
        self.assertEqual(self.bot.router.store.mode("w"), "default")


class ModeCommandTests(Flow):
    def test_mode_shows_and_sets(self):
        r = self.router()
        self.assertIn("@main is in chat mode", r.handle("!mode").text)
        r.handle("!mode w plan")
        self.assertEqual(r.store.mode("w"), "plan")
        self.assertIn("Plan mode is on for @w", r.handle("!mode w plan").text)
        r.handle("!mode w off")
        self.assertEqual(r.store.mode("w"), "chat")
        r.handle("!mode +edits")  # no session named: the one you used last
        self.assertEqual(r.store.mode("w"), "edits")
        self.assertIn("don't know the mode", r.handle("!mode w turbo").text)

    def test_commands_never_reach_the_ai(self):
        r = self.router()
        for text in ("!mode", "!mode w auto", "!mode w turbo", "!mode danger"):
            r.handle(text)
        self.assertEqual(self.backend.calls, [])

    def test_non_claude_backend_refuses_every_tool_mode(self):
        from tests.test_stream_bot import NoStreamBackend
        r = self.router()
        r.backend = NoStreamBackend()
        for mode in ("default", "plan", "edits", "auto", "danger"):
            self.assertIn("can't ask for approvals", r.handle(f"+{mode}").text, mode)


class TimeLimitTests(Flow):
    def test_a_runaway_auto_task_is_stopped(self):
        self.make_bot(auto_enabled=True, turn_timeout=0.3)
        self.backend.block = True
        self.say("@w +auto loop forever")
        self.assertTrue(wait_for(lambda: self.has("Task stopped (time limit of")))
        self.assertIsNone(self.bot.active)

    def test_approval_mode_has_no_time_limit_while_you_think(self):
        self.make_bot(turn_timeout=0.2)
        self.say("@w +default go")
        self.assertTrue(wait_for(lambda: self.has("wants to:")))
        import time
        time.sleep(0.5)  # longer than turn_timeout: waiting for your answer must not count
        self.assertIsNotNone(self.bot.active)
        self.say("yes")
        self.assertTrue(wait_for(lambda: self.has("[@w]\n\nran it")))


if __name__ == "__main__":
    unittest.main()
