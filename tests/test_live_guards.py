import os
import socket
import tempfile
import types
import unittest

from whatsclaw import config as C
from whatsclaw import livesocket as L
from whatsclaw import manage
from whatsclaw.approvals import Policy, claude_deny_rules
from whatsclaw.config import ConfigError, parse_config
from whatsclaw.hub import Hub
from whatsclaw.runtime import build_bot

UNIX = hasattr(socket, "AF_UNIX")


def agent(**kw):
    d = {"name": "a", "token_env": "TOK_LIVE"}
    d.update(kw)
    return d


class AgentCannotReachTheSocketTests(unittest.TestCase):
    """An agent must not be able to read the token or open the socket: that would let it type into your session as you."""

    def setUp(self):
        self.home = os.path.expanduser("~/.whatsclaw")
        self.policy = Policy(protected=[self.home])

    def verdict(self, command):
        return self.policy.check("s", "Bash", {"command": command}, command)

    def test_reading_the_token_is_blocked(self):
        for cmd in (f"cat {self.home}/agents/work/live.token", "cat ~/.whatsclaw/agents/work/live.token",
                    "cat agents/work/live.token", "python3 -c \"open('live.token').read()\"", "cp live.token /tmp/x"):
            self.assertEqual(self.verdict(cmd), "deny", cmd)

    def test_opening_the_socket_is_blocked(self):
        for cmd in (f"nc -U {self.home}/agents/work/live.sock", "socat - UNIX-CONNECT:~/.whatsclaw/agents/work/live.sock",
                    "ls ~/.whatsclaw/agents/work/live.sock"):
            self.assertEqual(self.verdict(cmd), "deny", cmd)

    def test_the_attach_and_detach_commands_are_off_limits_to_agents_like_the_rest(self):
        for cmd in ("whatsclaw attach", "whatsclaw attach work --quiet", "whatsclaw detach", "python3 -m whatsclaw attach"):
            self.assertEqual(self.verdict(cmd), "deny", cmd)

    def test_an_agents_own_workspace_stays_open(self):
        for cmd in (f"ls {self.home}/agents/work/workspaces/main", f"cat {self.home}/agents/work/workspaces/main/notes.txt"):
            self.assertEqual(self.verdict(cmd), "ask", cmd)

    def test_claude_gets_matching_deny_rules(self):
        rules = claude_deny_rules(self.home)
        self.assertIn("Bash(*live.token*)", rules)
        self.assertIn("Bash(*live.sock*)", rules)
        self.assertTrue(any(r.startswith("Read(") and r.endswith("agents/*/live.token)") for r in rules))
        self.assertTrue(any(r.startswith("Write(") and r.endswith("agents/*/live.*)") for r in rules))
        self.assertTrue(any(r.startswith("Edit(") and r.endswith("agents/*/live.*)") for r in rules))

    def test_the_rules_still_leave_workspaces_alone(self):
        rules = claude_deny_rules(self.home)
        self.assertFalse(any("workspaces" in r for r in rules))


class SettingTests(unittest.TestCase):
    def test_on_by_default(self):
        self.assertTrue(parse_config({"agent": [agent()]}).agents[0].live_socket)

    def test_an_agent_can_turn_it_off_and_defaults_apply(self):
        self.assertFalse(parse_config({"agent": [agent(live_socket=False)]}).agents[0].live_socket)
        cfg = parse_config({"defaults": {"live_socket": False}, "agent": [agent(name="x"), agent(name="y", live_socket=True)]})
        self.assertEqual([a.live_socket for a in cfg.agents], [False, True])

    def test_it_must_be_true_or_false(self):
        for bad in ("no", 0, 1, "false"):
            with self.assertRaises(ConfigError, msg=repr(bad)):
                parse_config({"agent": [agent(live_socket=bad)]})

    def test_it_is_not_passed_on_to_the_backend_as_an_option(self):
        self.assertNotIn("live_socket", parse_config({"agent": [agent(live_socket=False)]}).agents[0].options)


class RuntimeWiringTests(unittest.TestCase):
    def setUp(self):
        os.environ["TOK_LIVE"] = "x"

    def build(self, **kw):
        cfg = parse_config({"agent": [agent(**kw)]})
        with tempfile.TemporaryDirectory(prefix="wcr") as home:
            return build_bot(cfg.agents[0], cfg.defaults, home), home

    def test_a_server_is_made_but_not_started_until_the_bot_runs(self):
        bot, home = self.build()
        self.assertIsInstance(bot.live, L.LiveServer)
        self.assertIsNone(bot.live.token)
        self.assertFalse(os.path.exists(bot.live.sock_path))

    def test_the_server_shares_the_bots_feed_and_actions(self):
        bot, _ = self.build()
        self.assertIs(bot.live.hub, bot.hub)
        self.assertEqual(bot.live.on_say.__func__, type(bot).terminal_say)
        self.assertEqual(bot.live.on_stop.__func__, type(bot).terminal_stop)

    def test_turned_off_means_no_server(self):
        bot, _ = self.build(live_socket=False)
        self.assertIsNone(bot.live)


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="wcd")
        os.environ["TOK_LIVE"] = "x"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.home, ignore_errors=True)

    def status(self, **kw):
        lines = []
        a = parse_config({"agent": [agent(**kw)]}).agents[0]
        manage._live_status(a, self.home, lambda level, msg: lines.append((level, msg)))
        return lines

    def test_off(self):
        self.assertEqual(self.status(live_socket=False), [("ok", "live terminals: off (live_socket = false)")])

    @unittest.skipUnless(UNIX, "needs Unix sockets")
    def test_ready_when_whatsclaw_is_not_running(self):
        (level, msg), = self.status()
        self.assertEqual(level, "ok")
        self.assertIn("whatsclaw attach", msg)

    @unittest.skipUnless(UNIX, "needs Unix sockets")
    def test_counts_attached_terminals_when_running(self):
        server = L.LiveServer(C.agent_dir(self.home, "a"), Hub(), agent="a")
        self.assertTrue(server.start()[0])
        try:
            self.assertEqual(self.status(), [("ok", "live terminals: on, 0 attached now")])
            client = L.LiveClient(C.agent_dir(self.home, "a"))
            try:
                end = __import__("time").time() + 3
                while server.clients != 1 and __import__("time").time() < end:
                    __import__("time").sleep(0.01)
                self.assertEqual(self.status(), [("ok", "live terminals: on, 1 attached now")])
            finally:
                client.close()
        finally:
            server.stop()

    @unittest.skipIf(UNIX, "only where Unix sockets are missing")
    def test_a_warning_where_it_cannot_work(self):
        (level, msg), = self.status()
        self.assertEqual(level, "warn")
        self.assertIn("macOS and Linux", msg)

    def test_the_whole_doctor_report_has_the_line(self):
        out = []
        cfg_path = os.path.join(self.home, "config.toml")
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write('[[agent]]\nname = "a"\ntoken_env = "TOK_LIVE"\n')
        manage.cmd_doctor(types.SimpleNamespace(names=[], online=False), self.home, out=out.append, env={"TOK_LIVE": "x"})
        self.assertTrue(any("live terminals" in line for line in out), out)


if __name__ == "__main__":
    unittest.main()
