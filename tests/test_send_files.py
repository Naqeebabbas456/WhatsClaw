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
        path = os.path.join(self.d, rel)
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
        self.assertEqual(sendfiles.parse_path("~/Desktop/a.pdf"), os.path.join(home, "Desktop", "a.pdf"))
        self.assertEqual(sendfiles.parse_path("Desktop/a.pdf"), os.path.join(home, "Desktop", "a.pdf"))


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

    def test_off_by_default_and_says_how_to_turn_it_on(self):
        r = self.router(allowed=False)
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
        self.assertIn("Tell me which file", r.handle("!send").text)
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
