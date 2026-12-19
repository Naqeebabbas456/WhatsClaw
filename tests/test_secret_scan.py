import importlib.util
import os
import random
import shutil
import stat
import string
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "check_secrets.py")
spec = importlib.util.spec_from_file_location("check_secrets", SCRIPT)
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)


def fake_value(seed, n=40):
    """A random-looking value, built here so this file never contains a key-shaped string itself."""
    rng = random.Random(seed)
    return "".join(rng.choice(string.ascii_letters + string.digits) for _ in range(n))


ANTHROPIC = "sk-ant-" + fake_value(1)
GITHUB = "ghp_" + fake_value(2, 36)
AWS = "AKIA" + fake_value(3, 16).upper()
MY_TOKEN = "v" + fake_value(4, 30)


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


class Repo(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        git(self.root, "init", "-q")
        git(self.root, "config", "user.email", "t@example.com")
        git(self.root, "config", "user.name", "T")
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.env = {"WHATSCLAW_HOME": self.home}

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)

    def add(self, *paths):
        git(self.root, "add", "-f", *paths)

    def commit(self, message="m"):
        git(self.root, "commit", "-q", "-m", message, "--no-verify")

    def scan(self, *argv, env=None):
        lines = []
        code = cs.main(["--root", self.root, *argv], env=self.env if env is None else env, out=lines.append)
        return code, "\n".join(lines)


class PatternTests(Repo):
    def test_real_looking_keys_are_found_and_not_printed_in_full(self):
        self.write("a.py", f'KEY = "{ANTHROPIC}"\nGH = "{GITHUB}"\nAWS = "{AWS}"\n')
        code, out = self.scan()
        self.assertEqual(code, 1)
        for kind in ("Anthropic key or token", "GitHub token", "AWS access key id"):
            self.assertIn(kind, out)
        self.assertIn("a.py:1", out)
        for secret in (ANTHROPIC, GITHUB, AWS):
            self.assertNotIn(secret, out)

    def test_a_private_key_block_is_found(self):
        self.write("k.txt", "-----BEGIN " + "OPENSSH PRIVATE KEY-----\nabc\n")
        self.assertIn("private key block", self.scan()[1])

    def test_placeholders_and_names_are_not_secrets(self):
        self.write("ok.py", 'a = "sk-ant-' + "A" * 40 + '"\n'
                            'b = "sk-ant-api03-abcdefghijklmnopqrstuvwxyz"\n'
                            'token_env = "WHATSAPP_AGENT_TOKEN"\n'
                            'api_key = "your-api-key-goes-here-please"\n'
                            'password = "changeme-changeme-changeme"\n'
                            'secret = os.environ["MY_SECRET_VALUE_NAME"]\n')
        self.assertEqual(self.scan()[0], 0)

    def test_an_assigned_secret_is_found(self):
        self.write("c.py", f'api_key = "{fake_value(5, 28)}"\n')
        self.assertIn("secret assigned in text", self.scan()[1])

    def test_the_allow_mark_and_the_ignore_file_accept_a_finding_on_purpose(self):
        self.write("a.py", f'KEY = "{ANTHROPIC}"  # secret-scan: allow\n')
        self.assertEqual(self.scan()[0], 0)
        self.write("b.py", f'KEY = "{ANTHROPIC}"\n')
        self.assertEqual(self.scan()[0], 1)
        self.write(".secretscan-ignore", "# fixtures\nb.py\n")
        self.assertEqual(self.scan()[0], 0)

    def test_a_personal_home_folder_is_only_a_warning(self):
        self.write("a.py", 'p = "/Users/' + 'realperson/project"\nq = "/Users/x/ok"\n')
        code, out = self.scan()
        self.assertEqual(code, 0)
        self.assertIn("WARNING", out)
        self.assertIn("a.py:1", out)
        self.assertNotIn("a.py:2", out)
        self.assertEqual(self.scan("--strict")[0], 1)


class FileNameTests(Repo):
    def test_files_that_should_never_be_committed_are_found(self):
        for path in (".env", "keys/work.token", "agents/w/sessions.json", "x/guard.key", "deploy.pem", "agents/w/settings.json"):
            self.write(path, "x\n")
        code, out = self.scan()
        self.assertEqual(code, 1)
        for path in (".env:", "keys/work.token:", "sessions.json:", "guard.key:", "deploy.pem:", "settings.json:"):
            self.assertIn(path, out)

    def test_an_example_env_file_is_fine(self):
        self.write(".env.example", "KEY=\n")
        self.assertEqual(self.scan()[0], 0)

    def test_git_ignored_files_are_not_looked_at(self):
        self.write(".gitignore", ".env\n")
        self.write(".env", f"KEY={ANTHROPIC}\n")
        self.assertEqual(self.scan()[0], 0)


class EnvLeakTests(Repo):
    def test_the_value_of_an_environment_secret_is_found_even_in_an_ordinary_string(self):
        self.write("notes.txt", f"remember: {MY_TOKEN}\n")
        env = {**self.env, "MY_SERVICE_TOKEN": MY_TOKEN}
        code, out = self.scan(env=env)
        self.assertEqual(code, 1)
        self.assertIn("the value of environment variable MY_SERVICE_TOKEN", out)
        self.assertIn("notes.txt:1", out)
        self.assertNotIn(MY_TOKEN, out)
        self.assertEqual(self.scan("--no-env", env=env)[0], 0)

    def test_files_in_the_whatsclaw_keys_folder_count_as_secrets_too(self):
        os.makedirs(os.path.join(self.home, "keys"))
        with open(os.path.join(self.home, "keys", "work.key"), "w", encoding="utf-8") as f:
            f.write(MY_TOKEN + "\n")
        self.write("notes.txt", f"x {MY_TOKEN} y\n")
        code, out = self.scan()
        self.assertEqual(code, 1)
        self.assertIn("the key file work.key", out)
        self.assertNotIn(MY_TOKEN, out)

    def test_short_or_boring_variables_are_ignored(self):
        values = cs.known_secrets({"A_TOKEN": "short", "B_KEY": "aaaaaaaaaaaaaaaa", "C_SECRET": "/usr/local/bin/thing-here",
                                   "PATH": MY_TOKEN, "NOT_RELATED": MY_TOKEN, "D_PASSWORD": MY_TOKEN}, home=self.home)
        self.assertEqual([label for label, _ in values], ["environment variable D_PASSWORD"])


class ModeTests(Repo):
    def test_staged_looks_only_at_what_is_about_to_be_committed(self):
        self.write("clean.py", "x = 1\n")
        self.add("clean.py")
        self.commit()
        self.write("leaky.py", f'KEY = "{ANTHROPIC}"\n')        # not staged
        self.assertEqual(self.scan("--staged")[0], 0)
        self.add("leaky.py")
        code, out = self.scan("--staged")
        self.assertEqual(code, 1)
        self.assertIn("leaky.py:1", out)
        self.assertNotIn(ANTHROPIC, out)

    def test_staged_flags_a_file_that_should_not_be_committed(self):
        self.write("agents/w/sessions.json", "{}\n")
        self.add("agents/w/sessions.json")
        self.assertIn("sessions.json", self.scan("--staged")[1])

    def test_history_finds_a_secret_that_was_deleted_again(self):
        self.write("a.py", f'KEY = "{ANTHROPIC}"\n')
        self.add("a.py")
        self.commit("oops")
        self.write("a.py", "KEY = None\n")
        self.add("a.py")
        self.commit("remove it")
        self.assertEqual(self.scan()[0], 0)                     # the files are clean now...
        code, out = self.scan("--history")                      # ...but the history is not
        self.assertEqual(code, 1)
        self.assertIn("a.py:1 (commit ", out)
        self.assertNotIn(ANTHROPIC, out)

    def test_history_finds_a_sensitive_file_that_was_deleted_again(self):
        self.write(".env", "A=1\n")
        self.add(".env")
        self.commit()
        git(self.root, "rm", "-q", "-f", ".env")
        self.commit("remove")
        self.assertIn(".env", self.scan("--history")[1])

    def test_an_empty_repository_is_clean(self):
        self.assertEqual(self.scan("--history")[0], 0)
        self.assertEqual(self.scan("--staged")[0], 0)


@unittest.skipIf(sys.platform == "win32", "the hook is a shell script")
class HookTests(Repo):
    def test_the_hook_blocks_a_commit_with_a_secret_and_allows_a_clean_one(self):
        os.makedirs(os.path.join(self.root, "scripts"))
        shutil.copy(SCRIPT, os.path.join(self.root, "scripts", "check_secrets.py"))
        self.assertEqual(cs.main(["--root", self.root, "--install-hook"]), 0)
        hook = os.path.join(self.root, ".githooks", "pre-commit")
        self.assertTrue(os.stat(hook).st_mode & stat.S_IXUSR)
        got = subprocess.run(["git", "config", "--get", "core.hooksPath"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(got.stdout.strip(), ".githooks")
        env = {**os.environ, "WHATSCLAW_HOME": self.home}

        def commit(message):
            return subprocess.run(["git", "commit", "-q", "-m", message], cwd=self.root, capture_output=True, text=True, env=env)

        self.write("good.py", "x = 1\n")
        self.add("good.py", ".githooks", "scripts")
        self.assertEqual(commit("clean").returncode, 0)
        self.write("bad.py", f'KEY = "{ANTHROPIC}"\n')
        self.add("bad.py")
        blocked = commit("leak")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("Anthropic key or token", blocked.stdout + blocked.stderr)
        self.assertNotIn(ANTHROPIC, blocked.stdout + blocked.stderr)
        self.assertEqual(subprocess.run(["git", "log", "--oneline"], cwd=self.root, capture_output=True, text=True).stdout.count("\n"), 1)
        self.assertEqual(cs.main(["--root", self.root, "--remove-hook"]), 0)
        got = subprocess.run(["git", "config", "--get", "core.hooksPath"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(got.stdout.strip(), "")


@unittest.skipUnless(shutil.which("git") and os.path.isdir(os.path.join(ROOT, ".git")), "needs the git checkout")
class ThisRepositoryTests(unittest.TestCase):
    def test_this_repository_has_no_secrets_in_its_files_or_its_history(self):
        lines = []
        for mode in ([], ["--history"]):
            code = cs.main(["--root", ROOT, "--no-env", *mode], out=lines.append)
            self.assertEqual(code, 0, "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
