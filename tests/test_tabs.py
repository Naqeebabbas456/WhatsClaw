import shlex
import subprocess
import unittest

from whatsclaw import tabs

PY = "/opt/py/bin/python3"


class Rig:
    """A fake computer: which programs exist, what running one returns, and a record of every command."""

    def __init__(self, tools=(), codes=None, raises=None):
        self.tools, self.codes, self.raises = set(tools), codes or {}, raises
        self.ran, self.spawned, self.out = [], [], []

    def which(self, name):
        return "/bin/" + name if name in self.tools else None

    def run(self, argv):
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv), argv  # never a shell string
        self.ran.append(argv)
        if self.raises:
            raise self.raises
        return self.codes.get(argv[0] + (" " + argv[1] if len(argv) > 1 else ""), self.codes.get(argv[0], 0))

    def spawn(self, argv):
        assert isinstance(argv, list), argv
        self.spawned.append(argv)
        return 0

    def go(self, system, env=None, names=("a", "b"), verb="start", options=(("--agent", "work"),), home="", python=PY):
        return tabs.open_many(list(names), verb, list(options), home, self.out.append, env=env or {}, system=system,
                              which=self.which, run=self.run, spawn=self.spawn, python=python)


def unscript(arg):
    """The shell script inside an argument of the form: sh -c '<script>'."""
    parts = shlex.split(arg)
    assert parts[:2] == ["sh", "-c"] and len(parts) == 3, parts
    return parts[2]


class ChoiceTests(unittest.TestCase):
    def pick(self, system, tools=(), env=None):
        return tabs.method_for(system, env or {}, lambda n: "/x/" + n if n in tools else None)

    def test_each_system_uses_what_it_has(self):
        self.assertEqual(self.pick("win32", ["wt"]), "wt")
        self.assertEqual(self.pick("win32"), "console")
        self.assertEqual(self.pick("darwin", ["osascript"]), "terminal-app")
        self.assertEqual(self.pick("darwin", ["osascript", "tmux"], {"TMUX": "/tmp/x"}), "tmux-here")
        self.assertIsNone(self.pick("darwin"))
        self.assertEqual(self.pick("linux", ["tmux"]), "tmux-new")
        self.assertEqual(self.pick("linux", ["tmux"], {"TMUX": "/tmp/x"}), "tmux-here")
        self.assertIsNone(self.pick("linux"))

    def test_tmux_variable_without_tmux_installed_is_ignored(self):
        self.assertIsNone(self.pick("linux", [], {"TMUX": "/tmp/x"}))


class CommandTests(unittest.TestCase):
    def test_a_tab_runs_the_ordinary_single_name_command_with_only_the_options_given(self):
        self.assertEqual(tabs.argv_for(PY, "start", "a", [("--agent", "work"), ("--token", None), ("--model", "opus"), ("--mode", "")]),
                         [PY, "-m", "whatsclaw", "start", "a", "--agent", "work", "--model", "opus"])

    def test_the_script_keeps_the_home_waits_on_failure_and_survives_hostile_paths(self):
        hostile = "/tmp/a b/'x\"y$z/python"
        script = tabs.posix_script(tabs.argv_for(hostile, "start", "a", []), "/tmp/h o m e")
        words = shlex.split(script.split(" || ")[0])
        self.assertEqual(words[:2], ["env", "WHATSCLAW_HOME=/tmp/h o m e"])
        self.assertEqual(words[2], hostile)
        self.assertIn("|| {", script)
        self.assertIn("Press Enter", script)
        self.assertNotIn("env WHATSCLAW_HOME", tabs.posix_script([PY], ""))

    def test_applescript_strings_escape_only_backslash_and_quote(self):
        text = 'sh -c "a\\b" it\'s'
        lit = tabs.applescript_string(text)
        self.assertTrue(lit.startswith('"') and lit.endswith('"'))
        inner = lit[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        self.assertEqual(inner, text)

    def test_windows_commands_keep_the_window_open_and_carry_the_home_when_set(self):
        argv = [r"C:\Program Files\Python\python.exe", "-m", "whatsclaw", "start", "a"]
        self.assertEqual(tabs.windows_command(argv, "")[:2], ["cmd.exe", "/k"])
        self.assertEqual(tabs.windows_command(argv, "")[2:], argv)
        line = tabs.windows_command(argv, r"D:\my home")[2]
        self.assertTrue(line.startswith('set "WHATSCLAW_HOME=D:\\my home" && '))
        self.assertIn('"C:\\Program Files\\Python\\python.exe"', line)


class WindowsTests(unittest.TestCase):
    def test_windows_terminal_gets_one_command_with_a_tab_per_session(self):
        rig = Rig(["wt"])
        self.assertEqual(rig.go("win32"), 0)
        self.assertEqual(len(rig.ran), 1)
        argv = rig.ran[0]
        self.assertEqual(argv[:4], ["wt", "-w", "0", "new-tab"])
        self.assertEqual(argv.count("new-tab"), 2)
        self.assertEqual(argv.count(";"), 1)
        self.assertIn(["cmd.exe", "/k", PY, "-m", "whatsclaw", "start", "a", "--agent", "work"], [argv[i:i + 9] for i in range(len(argv))])
        self.assertEqual(argv[argv.index("--title") + 1], "a")
        self.assertTrue(any("Opened: @a, @b" in line for line in rig.out))

    def test_without_windows_terminal_each_session_gets_a_console_window(self):
        rig = Rig()
        self.assertEqual(rig.go("win32"), 0)
        self.assertEqual(rig.ran, [])
        self.assertEqual(len(rig.spawned), 2)
        self.assertEqual(rig.spawned[1][:2], ["cmd.exe", "/k"])
        self.assertIn("b", rig.spawned[1])

    def test_the_home_reaches_the_windows_tabs(self):
        rig = Rig(["wt"])
        rig.go("win32", home=r"D:\h")
        self.assertTrue(any("WHATSCLAW_HOME=D:\\h" in a for a in rig.ran[0]))


class PosixTests(unittest.TestCase):
    def test_inside_tmux_each_session_is_a_new_tmux_window(self):
        rig = Rig(["tmux", "osascript"])
        self.assertEqual(rig.go("darwin", env={"TMUX": "/tmp/t"}, home="/h"), 0)
        self.assertEqual([a[:4] for a in rig.ran], [["tmux", "new-window", "-n", "a"], ["tmux", "new-window", "-n", "b"]])
        words = shlex.split(unscript(rig.ran[0][4]).split(" || ")[0])
        self.assertEqual(words, ["env", "WHATSCLAW_HOME=/h", PY, "-m", "whatsclaw", "start", "a", "--agent", "work"])

    def test_on_a_mac_each_session_is_a_new_terminal_window(self):
        python = '/Users/x y/py"thon\\3'
        rig = Rig(["osascript"])
        self.assertEqual(rig.go("darwin", python=python), 0)
        self.assertEqual(len(rig.ran), 3)  # two sessions, then bring Terminal forward
        first = rig.ran[0]
        self.assertEqual(first[:2], ["osascript", "-e"])
        prefix, suffix = 'tell application "Terminal" to do script ', ""
        self.assertTrue(first[2].startswith(prefix))
        literal = first[2][len(prefix):]
        shell = literal[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        words = shlex.split(unscript(shell).split(" || ")[0])
        self.assertEqual(words[0], python)
        self.assertIn("activate", rig.ran[-1][2])

    def test_on_linux_a_detached_tmux_session_is_made_and_the_way_to_it_is_said(self):
        rig = Rig(["tmux"], codes={"tmux has-session": 1})
        self.assertEqual(rig.go("linux", names=("a", "b", "c")), 0)
        self.assertEqual(rig.ran[0], ["tmux", "has-session", "-t", "whatsclaw"])
        self.assertEqual(rig.ran[1][:7], ["tmux", "new-session", "-d", "-s", "whatsclaw", "-n", "a"])
        self.assertEqual([a[:5] for a in rig.ran[2:]], [["tmux", "new-window", "-t", "whatsclaw", "-n"]] * 2)
        self.assertTrue(any("tmux attach -t whatsclaw" in line for line in rig.out))

    def test_an_existing_tmux_session_just_gets_more_windows(self):
        rig = Rig(["tmux"], codes={"tmux has-session": 0})
        rig.go("linux")
        self.assertEqual([a[1] for a in rig.ran[1:]], ["new-window", "new-window"])


class FailureTests(unittest.TestCase):
    def test_nothing_to_open_windows_with_prints_the_commands_and_runs_nothing(self):
        rig = Rig()
        self.assertEqual(rig.go("linux", python="/opt/my py/python"), 0)
        self.assertEqual((rig.ran, rig.spawned), ([], []))
        text = "\n".join(rig.out)
        self.assertIn("each of these in its own terminal window", text)
        self.assertIn("'/opt/my py/python' -m whatsclaw start a --agent work", text)
        self.assertIn("whatsclaw start b", text)

    def test_a_window_that_cannot_be_opened_prints_the_commands_and_fails(self):
        rig = Rig(["osascript"], codes={"osascript": 1})
        self.assertEqual(rig.go("darwin"), 1)
        self.assertIn("Could not open the windows", "\n".join(rig.out))
        self.assertIn("whatsclaw start a", "\n".join(rig.out))

    def test_an_error_from_the_system_is_caught_the_same_way(self):
        rig = Rig(["wt"], raises=OSError("blocked"))
        self.assertEqual(rig.go("win32"), 1)
        self.assertIn("Could not open the windows (OSError)", rig.out[0])
        self.assertIn("whatsclaw start a", "\n".join(rig.out))

    def test_a_name_that_is_not_a_session_name_never_gets_near_a_command(self):
        rig = Rig(["tmux"])
        for bad in ("a b", "a;rm", "$(x)", "../x", "A", "", "a" * 31):
            with self.assertRaises(ValueError):
                rig.go("linux", names=("ok", bad))
        self.assertEqual(rig.ran, [])


class SafetyTests(unittest.TestCase):
    def test_secrets_in_the_environment_never_reach_a_command(self):
        env = {"TMUX": "/t", "WHATSAPP_AGENT_TOKEN": "wa-key-1", "CLAUDE_CODE_OAUTH_TOKEN": "oauth-secret-2"}
        rig = Rig(["tmux"])
        rig.go("linux", env=env)
        rig2 = Rig(["wt"])
        rig2.go("win32", env=env)
        for argv in rig.ran + rig2.ran:
            self.assertNotIn("wa-key-1", " ".join(argv))
            self.assertNotIn("oauth-secret-2", " ".join(argv))

    def test_no_launch_uses_a_shell_string_or_shell_true(self):
        import inspect
        source = inspect.getsource(tabs)
        self.assertNotIn("shell=True", source)
        self.assertNotIn("os.system", source)

    def test_the_real_launcher_runs_a_list_without_a_shell(self):
        calls = []
        real = subprocess.run
        subprocess.run = lambda argv, **kw: calls.append((argv, kw)) or subprocess.CompletedProcess(argv, 0)
        try:
            tabs.open_many(["a"], "start", [], "", lambda s: None, env={}, system="linux", which=lambda n: "/x/" + n, python=PY)
        finally:
            subprocess.run = real
        self.assertTrue(calls and all(isinstance(a, list) and not kw.get("shell") for a, kw in calls))


if __name__ == "__main__":
    unittest.main()
