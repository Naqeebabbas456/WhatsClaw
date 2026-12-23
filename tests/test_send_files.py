import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

from tests.test_bot import FakeClient, msg
from tests.test_guard import CONFIG, FakeTTY, Home
from tests.test_stream_bot import FakeBackend
from whatsclaw import config as C
from whatsclaw import guard, manage, sendfiles
from whatsclaw.approvals import GUARDED, claude_deny_rules
from whatsclaw.bot import Bot
from whatsclaw.router import Router
from whatsclaw.runtime import build_bot
from whatsclaw.sessions import SessionStore
from whatsclaw.state import State


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)

    def make(self, rel, data=b"hello"):
        path = os.path.join(self.d, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path


class ParsePathTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "backslash escapes are a shell habit on macOS and Linux")
    def test_shell_style_escaped_spaces_and_quotes(self):
        want = "/Users/x/Desktop/bd cv/My CV (updated).pdf"
        for typed in (r"/Users/x/Desktop/bd\ cv/My\ CV\ (updated).pdf", f'"{want}"', f"'{want}'",
                      f"“{want}”", f"  {want}  "):
            self.assertEqual(sendfiles.parse_path(typed), want, typed)

    def test_home_shortcut_and_relative_paths_start_from_the_home_folder(self):
        home = os.path.expanduser("~")
        want = os.path.join(home, "Desktop", "a.pdf")
        self.assertEqual(os.path.normpath(sendfiles.parse_path("~/Desktop/a.pdf")), want)   # Windows may keep a "/"
        self.assertEqual(os.path.normpath(sendfiles.parse_path("Desktop/a.pdf")), want)


class CheckTests(Tmp):
    def test_a_normal_file_is_ok_and_spaces_work(self):
        p = self.make("bd cv/Malik CV (updated email).pdf", b"%PDF-1.4 data")
        self.assertEqual(sendfiles.check(p), (p, None))

    def test_missing_folder_empty_and_too_big(self):
        self.assertIn("can't find", sendfiles.check(os.path.join(self.d, "nope.pdf"))[1])
        self.assertIn("folder", sendfiles.check(self.d)[1])
        self.assertIn("empty", sendfiles.check(self.make("e.txt", b""))[1])
        big = self.make("big.bin", b"x" * 2048)
        self.assertIn("MB", sendfiles.check(big, max_bytes=1024)[1])
        self.assertIn("Tell me which file", sendfiles.check("")[1])
        self.assertIn("Tell me which file", sendfiles.check("   ")[1])

    def test_secrets_are_never_sent(self):
        for rel in (".ssh/id_rsa", ".ssh/config", ".aws/credentials", ".gnupg/key.gpg", "proj/.env", "proj/.env.local",
                    "id_ed25519", "x/.netrc", "x/.git-credentials", "x/guard.key", ".kube/config"):
            p = self.make(rel)
            real, why = sendfiles.check(p)
            self.assertIsNone(real, rel)
            self.assertIn("won't send", why, rel)

    @unittest.skipIf(sys.platform == "win32", "symlinks need extra rights on Windows")
    def test_a_link_to_a_secret_is_refused_too(self):
        secret = self.make(".ssh/id_rsa", b"KEY")
        link = os.path.join(self.d, "innocent.txt")
        os.symlink(secret, link)
        self.assertIsNone(sendfiles.check(link)[0])

    def test_whatsclaws_own_folder_is_off_limits(self):
        home = os.path.join(self.d, ".whatsclaw")
        p = self.make(".whatsclaw/agents/dev/workspaces/main/notes.md")
        real, why = sendfiles.check(p, protected=[home])
        self.assertIsNone(real)
        self.assertIn("WhatsClaw's own", why)
        other = self.make("Desktop/notes.md")
        self.assertEqual(sendfiles.check(other, protected=[home]), (other, None))

    def test_a_folder_with_a_similar_name_is_not_blocked(self):
        p = self.make("my.ssh.notes/readme.md")
        self.assertEqual(sendfiles.check(p), (p, None))


class RouterSendTests(Tmp):
    def router(self, allowed=True, **kw):
        self.audit = []
        opts = dict(agent_name="dev", send_allowed=lambda: allowed,
                    send_audit=lambda s, a, o: self.audit.append((s, a, o)), protected=[os.path.join(self.d, ".wc")])
        opts.update(kw)
        return Router(SessionStore(os.path.join(self.d, "s.json")), FakeBackend(), os.path.join(self.d, "ws"), **opts)

    def test_with_no_allowed_folders_and_no_switch_it_says_how_to_turn_it_on(self):
        r = self.router(allowed=False, send_roots=[])
        reply = r.handle("!send /etc/hosts")
        self.assertEqual(reply.files, [])
        self.assertIn("whatsclaw allow-send dev", reply.text)
        self.assertEqual(self.audit, [])

    def test_sends_the_real_file_without_copying_it(self):
        p = self.make("bd cv/Malik CV.pdf", b"%PDF-1.4")
        before = set(os.listdir(self.d))
        reply = self.router().handle(f"!send {p}")
        self.assertEqual([(f.path, f.name, f.mime) for f in reply.files], [(p, "Malik CV.pdf", "application/pdf")])
        self.assertIn("Malik CV.pdf", reply.text)
        self.assertEqual(set(os.listdir(self.d)) - before - {"ws"}, set())  # nothing was copied next to it
        self.assertEqual(self.audit[0][2], "sent")
        self.assertIn(p, self.audit[0][1])

    def test_works_with_quotes_and_in_any_letter_case(self):
        p = self.make("a b/c d.txt")
        for text in (f'!send "{p}"', f"!SEND {p}", f"!send   {p}  "):
            self.assertEqual(len(self.router().handle(text).files), 1, text)

    def test_no_path_a_missing_file_and_a_secret_get_a_clear_answer(self):
        r = self.router()
        self.assertIn("!send /full/path/to/file", r.handle("!send").text)
        self.assertIn("can't find", r.handle("!send /nope/none.pdf").text)
        secret = self.make(".ssh/id_rsa")
        reply = r.handle(f"!send {secret}")
        self.assertEqual(reply.files, [])
        self.assertIn("won't send", reply.text)
        self.assertTrue(any(o.startswith("refused") for _, _, o in self.audit))

    def test_whatsclaws_folder_is_refused(self):
        p = self.make(".wc/config.toml")
        self.assertIn("WhatsClaw's own", self.router().handle(f"!send {p}").text)

    def test_other_messages_are_not_mistaken_for_send(self):
        r = self.router()
        self.assertNotIn("Sending", r.handle("please !sendall the files").text)
        self.assertEqual(self.audit, [])


class ReplyBackend(FakeBackend):
    """Answers every message with a fixed reply, and keeps the prompt it was given."""
    resumable = True

    def __init__(self, reply):
        super().__init__()
        self.reply, self.prompts = reply, []

    def ask(self, text, session_id=None, label=None, attachments=(), workdir=None, **kw):
        self.prompts.append(text)
        return self.reply, session_id or "sid-1"


class AgentSendTests(Tmp):
    def router(self, reply, allowed=True):
        self.audit = []
        self.backend = ReplyBackend(reply)
        return Router(SessionStore(os.path.join(self.d, "s.json")), self.backend, os.path.join(self.d, "ws"),
                      agent_name="dev", send_allowed=lambda: allowed,
                      send_audit=lambda s, a, o: self.audit.append((s, a, o)),
                      protected=[os.path.join(self.d, ".wc")])

    def test_the_agent_can_send_a_computer_file_when_it_is_turned_on(self):
        p = self.make("Desktop/bd cv/CV (updated email).pdf", b"%PDF-1.4")
        r = self.router(f'Here it is.\n<send file="{p}"/>')
        reply = r.handle("send me my cv")
        self.assertEqual([(f.path, f.name) for f in reply.files], [(p, "CV (updated email).pdf")])
        self.assertEqual(reply.text, "[@main]\n\nHere it is.")
        self.assertEqual(self.audit[0][2], "sent (asked for by the agent)")
        self.assertTrue(os.path.isfile(p))

    def test_it_is_refused_when_turned_off_and_the_reply_says_how_to_enable(self):
        p = self.make("Desktop/CV.pdf")
        reply = self.router(f'<send file="{p}"/>', allowed=False).handle("send me my cv")
        self.assertEqual(reply.files, [])
        self.assertIn("whatsclaw allow-send dev", reply.text)
        self.assertEqual(self.audit, [])

    def test_secrets_are_refused_even_when_turned_on(self):
        p = self.make(".ssh/id_rsa", b"KEY")
        reply = self.router(f'<send file="{p}"/>').handle("send my key")
        self.assertEqual(reply.files, [])
        self.assertIn("won't send", reply.text)
        self.assertTrue(self.audit[0][2].startswith("refused"))

    def test_the_outbox_still_works_without_the_switch(self):
        r = self.router('<send file="outbox/a.txt"/>', allowed=False)
        out = os.path.join(r.workspace("main"), "outbox")
        os.makedirs(out)
        with open(os.path.join(out, "a.txt"), "w") as f:
            f.write("hi")
        self.assertEqual([f.name for f in r.handle("go").files], ["a.txt"])

    def test_a_full_path_into_the_outbox_is_not_treated_as_outside(self):
        r = self.router("")
        out = os.path.join(r.workspace("main"), "outbox")
        os.makedirs(out)
        inside = os.path.join(out, "b.txt")
        with open(inside, "w") as f:
            f.write("x")
        r.backend.reply = f'<send file="{inside}"/>'
        self.assertEqual([f.name for f in r.handle("go").files], ["b.txt"])
        self.assertEqual(self.audit, [])  # no computer-file send happened

    def test_the_note_is_added_every_turn_only_when_turned_on(self):
        on = self.router("ok")
        on.handle("hello")
        self.assertIn("turned ON", on.backend.prompts[0])
        off = self.router("ok", allowed=False)
        off.handle("hello")
        self.assertNotIn("turned ON", off.backend.prompts[0])

    def test_the_example_path_echoed_back_is_not_a_request(self):
        reply = self.router('Use <send file="/full/path/to/file"/> to send.').handle("how do I send a file?")
        self.assertEqual(reply.files, [])
        self.assertNotIn("could not send", reply.text)
        self.assertEqual(self.audit, [])

    def test_a_missing_file_is_explained(self):
        reply = self.router(f'<send file="{os.path.join(self.d, "nope.pdf")}"/>').handle("send it")
        self.assertEqual(reply.files, [])
        self.assertIn("could not send nope.pdf", reply.text)
        self.assertIn("can't find", reply.text)


class StateTableTests(Tmp):
    """The three states: no switch (allowed folders only), and the switch on (anywhere, and the agent can send)."""

    def router(self, allowed, roots, reply="ok"):
        self.audit = []
        self.backend = ReplyBackend(reply)
        return Router(SessionStore(os.path.join(self.d, "s.json")), self.backend, os.path.join(self.d, "ws"),
                      agent_name="dev", send_allowed=lambda: allowed, send_roots=roots,
                      send_audit=lambda s, a, o: self.audit.append((s, a, o)), protected=[os.path.join(self.d, ".wc")])

    def setUp(self):
        super().setUp()
        self.desk = os.path.join(self.d, "Desktop")
        self.cv = self.make("Desktop/bd cv/CV (updated email).pdf", b"%PDF-1.4")
        self.other = self.make("Projects/plan.pdf", b"%PDF-1.4")

    def test_no_switch_manual_send_works_inside_an_allowed_folder(self):
        reply = self.router(False, [self.desk]).handle(f"!send {self.cv}")
        self.assertEqual([f.name for f in reply.files], ["CV (updated email).pdf"])
        self.assertEqual(self.audit[0][2], "sent")

    def test_no_switch_manual_send_outside_the_folders_says_how_to_allow_it(self):
        reply = self.router(False, [self.desk]).handle(f"!send {self.other}")
        self.assertEqual(reply.files, [])
        self.assertIn("isn't in an allowed folder (Desktop)", reply.text)
        self.assertIn("whatsclaw allow-send dev", reply.text)

    def test_no_switch_the_agent_cannot_send_a_computer_file_and_the_reply_explains_both_ways(self):
        reply = self.router(False, [self.desk], f'<send file="{self.cv}"/>').handle("send me my cv")
        self.assertEqual(reply.files, [])
        self.assertIn("!send /full/path/to/file", reply.text)
        self.assertIn("whatsclaw allow-send dev", reply.text)
        self.assertEqual(self.audit, [])

    def test_switch_on_manual_send_works_from_anywhere(self):
        reply = self.router(True, [self.desk]).handle(f"!send {self.other}")
        self.assertEqual([f.name for f in reply.files], ["plan.pdf"])

    def test_switch_on_the_agent_sends_from_anywhere_too(self):
        reply = self.router(True, [self.desk], f'<send file="{self.other}"/>').handle("send the plan")
        self.assertEqual([f.name for f in reply.files], ["plan.pdf"])

    def test_the_never_sent_list_holds_in_every_state(self):
        secret = self.make("Desktop/.ssh/id_rsa", b"KEY")
        for allowed in (False, True):
            reply = self.router(allowed, [self.desk]).handle(f"!send {secret}")
            self.assertEqual(reply.files, [], allowed)
            self.assertIn("won't send", reply.text)

    def test_the_bare_command_explains_the_current_state(self):
        off = self.router(False, [self.desk]).handle("!send").text
        self.assertIn("Desktop", off)
        self.assertIn("whatsclaw allow-send dev", off)
        on = self.router(True, [self.desk]).handle("!send").text
        self.assertIn("any folder", on)
        self.assertIn("plain words", on)
        self.assertIn("disallow-send dev", on)

    def test_a_missing_default_folder_set_means_off(self):
        reply = self.router(False, [os.path.join(self.d, "no-such-folder")]).handle(f"!send {self.cv}")
        self.assertIn("allow-send dev", reply.text)
        self.assertEqual(reply.files, [])


class NameLookupTests(Tmp):
    """!send CV.pdf and <send file="CV.pdf"/>: a bare name is looked up in the allowed folders."""

    def setUp(self):
        super().setUp()
        self.desk = os.path.join(self.d, "Desktop")
        self.now = [1000.0]
        self.audit = []
        os.makedirs(self.desk)

    def router(self, allowed=False, reply="ok", roots=None):
        self.backend = ReplyBackend(reply)
        r = Router(SessionStore(os.path.join(self.d, "s.json")), self.backend, os.path.join(self.d, "ws"),
                   agent_name="dev", send_allowed=lambda: allowed, send_roots=[self.desk] if roots is None else roots,
                   send_audit=lambda s, a, o: self.audit.append((s, a, o)), protected=[os.path.join(self.d, ".wc")],
                   clock=lambda: self.now[0])
        return r

    def test_a_name_is_found_in_a_subfolder_of_an_allowed_folder(self):
        p = self.make("Desktop/bd cv/CV (updated email).pdf", b"%PDF")
        reply = self.router().handle("!send CV (updated email).pdf")
        self.assertEqual([f.path for f in reply.files], [p])

    def test_quotes_escapes_and_letter_case_do_not_matter(self):
        p = self.make("Desktop/My CV.pdf", b"%PDF")
        texts = ['!send "my cv.pdf"', "!send MY CV.PDF"]
        if sys.platform != "win32":   # on Windows a backslash is the path separator, not a shell escape
            texts.append("!send My\\ CV.pdf")
        for text in texts:
            self.assertEqual([f.path for f in self.router().handle(text).files], [p], text)

    def test_nothing_found_says_where_it_looked_and_how_to_give_a_path(self):
        reply = self.router().handle("!send nothing.pdf")
        self.assertEqual(reply.files, [])
        self.assertIn("couldn't find a file called nothing.pdf in Desktop", reply.text)
        self.assertIn("!send ~/Desktop/nothing.pdf", reply.text)

    def test_several_matches_give_a_numbered_list_and_a_number_picks_one(self):
        a = self.make("Desktop/a/CV.pdf", b"A")
        b = self.make("Desktop/b/CV.pdf", b"B")
        r = self.router()
        reply = r.handle("!send CV.pdf")
        self.assertEqual(reply.files, [])
        self.assertIn("2 files are called CV.pdf", reply.text)
        self.assertIn("1. ", reply.text)
        self.assertIn("2. ", reply.text)
        picked = r.handle("!send 2")
        self.assertEqual([f.path for f in picked.files], [b])
        self.assertEqual(r.handle("!send 1").text.split(".")[0], "There's no list to choose from")  # one pick per list

    def test_a_bad_number_keeps_the_list_and_an_old_list_expires(self):
        self.make("Desktop/a/CV.pdf")
        self.make("Desktop/b/CV.pdf")
        r = self.router()
        r.handle("!send CV.pdf")
        self.assertIn("1 to 2", r.handle("!send 9").text)
        self.assertEqual(len(r.handle("!send 1").files), 1)  # the list was still there
        r.handle("!send CV.pdf")
        self.now[0] += 601
        self.assertIn("no list to choose from", r.handle("!send 1").text)

    def test_a_number_with_no_list_is_explained(self):
        self.assertIn("no list to choose from", self.router().handle("!send 3").text)

    def test_the_agent_can_ask_for_a_bare_name_when_the_switch_is_on(self):
        p = self.make("Desktop/bd cv/CV.pdf", b"%PDF")
        reply = self.router(True, 'Here you go.\n<send file="CV.pdf"/>').handle("send my cv")
        self.assertEqual([f.path for f in reply.files], [p])
        self.assertEqual(self.audit[-1][2], "sent (asked for by the agent)")

    def test_the_agent_asking_for_a_name_with_several_matches_lists_them_and_you_can_pick(self):
        self.make("Desktop/a/CV.pdf")
        b = self.make("Desktop/b/CV.pdf")
        r = self.router(True, '<send file="CV.pdf"/>')
        reply = r.handle("send my cv")
        self.assertEqual(reply.files, [])
        self.assertIn("2 files are called CV.pdf", reply.text)
        self.assertEqual([f.path for f in r.handle("!send 2").files], [b])

    def test_a_file_in_the_outbox_wins_over_the_same_name_on_the_computer(self):
        self.make("Desktop/report.txt", b"from the desktop")
        r = self.router(True, '<send file="report.txt"/>')
        out = os.path.join(r.workspace("main"), "outbox")
        os.makedirs(out)
        with open(os.path.join(out, "report.txt"), "w") as f:
            f.write("from the outbox")
        self.assertEqual([f.path for f in r.handle("go").files], [os.path.realpath(os.path.join(out, "report.txt"))])

    def test_the_agent_cannot_look_things_up_without_the_switch(self):
        self.make("Desktop/CV.pdf")
        reply = self.router(False, '<send file="CV.pdf"/>').handle("send my cv")
        self.assertEqual(reply.files, [])
        self.assertIn("allow-send dev", reply.text)

    def test_with_the_switch_on_the_home_folder_is_searched_too(self):
        p = self.make("Projects/deep/plan.pdf", b"%PDF")
        with mock.patch("os.path.expanduser", side_effect=lambda x: self.d if x == "~" else x):
            reply = self.router(True, roots=[self.desk]).handle("!send plan.pdf")
        self.assertEqual([f.path for f in reply.files], [p])

    def test_without_the_switch_only_the_allowed_folders_are_searched(self):
        self.make("Projects/plan.pdf")
        reply = self.router().handle("!send plan.pdf")
        self.assertEqual(reply.files, [])
        self.assertIn("couldn't find", reply.text)

    def test_secrets_are_never_found_by_name(self):
        self.make("Desktop/proj/.env", b"KEY=1")
        reply = self.router().handle("!send .env")
        self.assertEqual(reply.files, [])


class SearchLimitTests(Tmp):
    def test_depth_hidden_and_system_folders(self):
        shallow = self.make("a/b/c/d/x.pdf")            # depth 4: found
        self.make("a/b/c/d/e/x.pdf")                    # depth 5: too deep
        self.make(".hidden/x.pdf")
        self.make("node_modules/x.pdf")
        self.make("Library/x.pdf")
        self.assertEqual(sendfiles.find_by_name("x.pdf", [self.d]), [shallow])

    @unittest.skipIf(os.name == "nt", "symlinks need extra rights on Windows")
    def test_links_to_folders_are_not_followed(self):
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside, True)
        with open(os.path.join(outside, "x.pdf"), "w") as f:
            f.write("x")
        os.symlink(outside, os.path.join(self.d, "link"))
        self.assertEqual(sendfiles.find_by_name("x.pdf", [self.d]), [])

    def test_the_search_stops_when_time_runs_out(self):
        self.make("a/x.pdf")
        ticks = iter([0, 100, 200, 300, 400, 500, 600])
        self.assertEqual(sendfiles.find_by_name("x.pdf", [self.d], now=lambda: next(ticks)), [])

    def test_a_flood_of_matches_is_capped(self):
        for i in range(20):
            self.make(f"d{i:02d}/x.pdf")
        self.assertEqual(len(sendfiles.find_by_name("x.pdf", [self.d])), sendfiles.MAX_MATCHES + 1)


class BotSendTests(Tmp):
    def test_the_original_file_is_still_there_after_sending(self):
        p = self.make("Desktop/cv.pdf", b"%PDF-1.4")
        client = FakeClient()
        r = Router(SessionStore(os.path.join(self.d, "s.json")), FakeBackend(), os.path.join(self.d, "ws"),
                   agent_name="dev", send_allowed=lambda: True)
        bot = Bot(client, r, State(os.path.join(self.d, "st.json")), os.path.join(self.d, "stage"), max_age=900,
                  now=lambda: 1010, typing_every=3600, file_gap=0)
        bot.handle_message(msg("m1", f"!send {p}"), True)
        self.assertIn(("user:1", "FILE:cv.pdf:application/pdf"), client.sent)
        self.assertTrue(os.path.isfile(p))
        with open(p, "rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4")


class AllowSendCommandTests(Home, unittest.TestCase):
    def run_cmd(self, fn=None, name="dev", typed=None, env=None, tty=True):
        out, prompts = [], []
        code = "4321"

        def ask(prompt):
            prompts.append(prompt)
            if typed == "EOF":
                raise EOFError
            return code if typed is None else typed
        if fn is manage.cmd_disallow_send:
            result = fn(types.SimpleNamespace(name=name), self.home, out=out.append, env={})
        else:
            result = manage.cmd_allow_send(types.SimpleNamespace(name=name), self.home, out=out.append, ask=ask,
                                           env=env or {}, stdin=FakeTTY(tty), stdout=FakeTTY(tty), make_code=lambda: code)
        return result, "\n".join(out), prompts

    def router_for(self, name="dev"):
        cfg = C.load_config(self.home, {})
        agent = cfg.agent(name)
        return build_bot(agent, cfg.defaults, self.home, env={agent.token_env: "k"}).router

    def test_locked_until_a_person_unlocks_it(self):
        self.assertFalse(self.router_for().send_allowed())
        code, out, _ = self.run_cmd()
        self.assertEqual(code, 0)
        self.assertIn("SEND FILES", out)
        self.assertIn("whatsclaw disallow-send dev", out)
        self.assertTrue(self.router_for().send_allowed())
        self.assertFalse(self.router_for("docs").send_allowed())  # only the named agent
        self.assertIs(C.load_config(self.home, {}).agent("dev").allow_send_files, True)

    def test_wrong_code_changes_nothing(self):
        for typed in ("0000", "", "EOF"):
            self.assertEqual(self.run_cmd(typed=typed)[0], 1, typed)
        self.assertFalse(self.router_for().send_allowed())
        self.assertEqual(self.text(), CONFIG)

    def test_refused_inside_an_agent_and_without_a_terminal(self):
        for kwargs in ({"env": {guard.AGENT_ENV: "1"}}, {"tty": False}):
            code, _, prompts = self.run_cmd(**kwargs)
            self.assertEqual(code, 2)
            self.assertEqual(prompts, [])
        self.assertFalse(self.router_for().send_allowed())

    def test_editing_the_files_by_hand_unlocks_nothing(self):
        C.set_agent_key(self.home, "dev", "allow_send_files", True)
        self.settings("dev").set("allow_send_files", True)
        self.settings("dev").set("send_auth", "a" * 64)
        self.assertFalse(self.router_for().send_allowed())

    def test_the_dangerous_mode_unlock_cannot_stand_in_for_this_one(self):
        manage.cmd_allow_dangerous(types.SimpleNamespace(name="dev"), self.home, out=lambda *_: None,
                                   ask=lambda p: "1234", env={}, stdin=FakeTTY(), stdout=FakeTTY(),
                                   make_code=lambda: "1234")
        token = self.settings("dev").get("dangerous_auth")
        self.settings("dev").set("allow_send_files", True)
        self.settings("dev").set("send_auth", token)
        self.assertFalse(self.router_for().send_allowed())

    def test_revoking_takes_effect_at_once(self):
        self.run_cmd()
        r = self.router_for()
        self.assertTrue(r.send_allowed())
        code, out, _ = self.run_cmd(manage.cmd_disallow_send)
        self.assertEqual(code, 0)
        self.assertFalse(r.send_allowed())
        self.assertIs(C.load_config(self.home, {}).agent("dev").allow_send_files, False)

    def test_unknown_agent_and_ambiguous_choice(self):
        code, out, _ = self.run_cmd(name="nobody")
        self.assertEqual(code, 1)
        self.assertIn("dev, docs", out)
        code, out, _ = self.run_cmd(name=None)
        self.assertEqual(code, 1)
        self.assertIn("whatsclaw allow-send NAME", out)

    def test_no_flag_can_skip_the_code(self):
        from whatsclaw.cli import build_parser
        parser = build_parser(self.home)
        for flag in ("--yes", "-y", "--force", "--code"):
            with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                parser.parse_args(["allow-send", "dev", flag])

    def test_a_send_is_written_to_the_audit_log(self):
        self.run_cmd()
        p = os.path.join(self.home, "note.txt")
        with open(p, "w") as f:
            f.write("hi")
        r = self.router_for()
        r.protected = []
        r.handle(f"!send {p}")
        log = os.path.join(C.agent_dir(self.home, "dev"), "audit.log")
        with open(log, encoding="utf-8") as f:
            self.assertIn('"tool": "send"', f.read())


class AgentGuardTests(unittest.TestCase):
    def test_an_agent_cannot_run_or_read_the_send_unlock(self):
        blocked = ["whatsclaw allow-send dev", "python -c \"import whatsclaw.manage\" # allow_send", "cat x/send_auth",
                   "whatsclaw disallow-send dev"]
        for cmd in blocked:
            self.assertTrue(any(g.search(cmd) for g in GUARDED), cmd)
        rules = claude_deny_rules(os.path.join(os.path.expanduser("~"), ".whatsclaw"))
        for r in ("Bash(*allow-send*)", "Bash(*allow_send*)", "Bash(*send_auth*)"):
            self.assertIn(r, rules)

    def test_agents_are_told_how_to_get_a_file_from_elsewhere(self):
        from whatsclaw.outbound import PROTOCOL
        self.assertIn("!send /full/path/to/file", PROTOCOL)


if __name__ == "__main__":
    unittest.main()
