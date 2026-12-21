import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from whatsclaw import session_delete as sd

SID = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-8888-7777-6666-555555555555"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = os.path.join(self.tmp, "claude")
        self.root = os.path.join(self.config, "projects")
        self.workspaces = os.path.join(self.tmp, "ws")
        self.work = os.path.join(self.workspaces, "cv")
        os.makedirs(os.path.join(self.work, "inbox"))
        with open(os.path.join(self.work, "inbox", "a.pdf"), "wb") as f:
            f.write(b"x" * 2048)
        with open(os.path.join(self.work, "history.json"), "w") as f:
            f.write("[]")
        self.proj = os.path.join(self.root, "-proj-cv")
        os.makedirs(self.proj)

    def session_file(self, sid=SID, cwd=None, folder=None):
        cwd = self.work if cwd is None else cwd
        folder = folder or self.proj
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, sid + ".jsonl")
        with open(path, "w") as f:
            f.write(json.dumps({"type": "user", "cwd": cwd, "message": {"content": "my secret question"}}) + "\n")
            f.write(json.dumps({"type": "assistant", "cwd": cwd, "message": {"content": "an answer"}}) + "\n")
        return path

    def extras(self, sid=SID):
        made = []
        for rel in (os.path.join(self.proj, sid), os.path.join(self.config, "file-history", sid),
                    os.path.join(self.config, "session-env", sid)):
            os.makedirs(rel)
            with open(os.path.join(rel, "f"), "w") as f:
                f.write("data")
            made.append(rel)
        return made

    def history(self, lines):
        path = os.path.join(self.config, "history.jsonl")
        with open(path, "w") as f:
            f.write("".join(lines))
        return path

    def plan(self, backend="claude-cli", sid=SID, media=(), sess=True):
        entry = {"backend": backend, "id": sid} if sess else None
        return sd.plan("cv", entry, self.work, self.workspaces, self.root, media)


class PlanTests(Base):
    def test_plan_lists_everything_and_changes_nothing(self):
        jsonl = self.session_file()
        extras = self.extras()
        hist = self.history([json.dumps({"sessionId": SID, "display": "q"}) + "\n",
                             json.dumps({"sessionId": OTHER, "display": "keep"}) + "\n"])
        before = open(hist).read()
        p = self.plan(media=["m1", "m2"])
        kinds = sorted(i.kind for i in p.items)
        self.assertEqual(kinds, ["claude-file", "claude-folder", "claude-folder", "claude-folder", "workspace"])
        self.assertEqual(p.history_lines, 1)
        self.assertEqual(p.media_ids, ["m1", "m2"])
        self.assertTrue(os.path.exists(jsonl) and all(os.path.exists(e) for e in extras))
        self.assertTrue(os.path.isdir(self.work))
        self.assertEqual(open(hist).read(), before)

    def test_the_preview_says_what_and_never_shows_conversation_text(self):
        self.session_file()
        text = sd.describe(self.plan(media=["m1"]))
        self.assertIn("Delete @cv for good?", text)
        self.assertIn("WhatsApp: 1 file", text)
        self.assertIn("can't be undone", text)
        self.assertIn("stay until you delete them in WhatsApp", text)
        self.assertNotIn("secret question", text)

    def test_a_terminal_session_is_left_alone(self):
        elsewhere = os.path.join(self.tmp, "elsewhere", "project")
        jsonl = self.session_file(cwd=elsewhere)
        p = self.plan()
        self.assertEqual([i.kind for i in p.items], ["workspace"])
        self.assertTrue(any("terminal" in n for n in p.notes))
        sd.execute(p)
        self.assertTrue(os.path.exists(jsonl))

    def test_a_file_with_no_folder_recorded_is_left_alone(self):
        path = os.path.join(self.proj, SID + ".jsonl")
        with open(path, "w") as f:
            f.write(json.dumps({"type": "summary"}) + "\n")
        self.assertEqual([i.kind for i in self.plan().items], ["workspace"])

    def test_not_a_whole_session_id(self):
        self.session_file()
        p = self.plan(sid="11111111")
        self.assertEqual([i.kind for i in p.items], ["workspace"])
        self.assertTrue(p.notes)
        self.assertEqual(p.session_id, "")

    def test_a_missing_claude_file_is_noted(self):
        p = self.plan()
        self.assertTrue(any("already gone" in n for n in p.notes))

    def test_other_backends(self):
        self.assertTrue(any("Codex" in n for n in self.plan(backend="codex-cli").notes))
        for backend in ("anthropic-api", "command"):
            p = self.plan(backend=backend)
            self.assertEqual([i.kind for i in p.items], ["workspace"])
            self.assertEqual(p.notes, [])

    def test_no_session_still_clears_the_workspace(self):
        p = self.plan(sess=False)
        self.assertEqual([i.kind for i in p.items], ["workspace"])

    def test_nothing_to_delete(self):
        shutil.rmtree(self.work)
        self.assertTrue(self.plan(sess=False).nothing)

    def test_a_symlinked_workspace_is_not_followed(self):
        target = os.path.join(self.tmp, "precious")
        os.makedirs(target)
        open(os.path.join(target, "keep"), "w").write("x")
        shutil.rmtree(self.work)
        os.symlink(target, self.work)
        p = self.plan(sess=False)
        self.assertEqual(p.items, [])
        self.assertTrue(p.notes)
        sd.execute(p)
        self.assertTrue(os.path.exists(os.path.join(target, "keep")))

    def test_a_symlinked_session_folder_is_not_followed(self):
        self.session_file()
        precious = os.path.join(self.tmp, "precious")
        os.makedirs(precious)
        link = os.path.join(self.config, "file-history", SID)
        os.makedirs(os.path.dirname(link))
        os.symlink(precious, link)
        p = self.plan()
        self.assertNotIn(link, [i.path for i in p.items])
        sd.execute(p)
        self.assertTrue(os.path.isdir(precious))


class ExecuteTests(Base):
    def test_only_this_session_is_removed(self):
        jsonl = self.session_file()
        other = self.session_file(sid=OTHER, cwd=os.path.join(self.workspaces, "other"))
        extras = self.extras()
        other_extra = os.path.join(self.config, "file-history", OTHER)
        os.makedirs(other_extra)
        hist = self.history(["not json at all\n",
                             json.dumps({"sessionId": SID, "display": "a"}) + "\n",
                             json.dumps({"sessionId": SID.upper(), "display": "b"}) + "\n",
                             json.dumps({"sessionId": OTHER, "display": "keep"}) + "\n",
                             json.dumps(["list"]) + "\n"])
        p = self.plan()
        r = sd.execute(p)
        self.assertEqual(r.failed, [])
        self.assertFalse(os.path.exists(jsonl))
        self.assertFalse(os.path.exists(self.work))
        self.assertFalse(any(os.path.exists(e) for e in extras))
        self.assertTrue(os.path.exists(other) and os.path.isdir(other_extra))
        left = open(hist).read().splitlines()
        self.assertEqual(r.history_lines, 2)   # the id spelled in upper case is the same session
        self.assertEqual(len(left), 3)
        self.assertIn("not json at all", left)
        self.assertIn(json.dumps({"sessionId": OTHER, "display": "keep"}), left)
        self.assertIn(json.dumps(["list"]), left)

    def test_a_read_only_file_is_removed(self):
        os.chmod(os.path.join(self.work, "inbox", "a.pdf"), 0o444)
        os.chmod(os.path.join(self.work, "inbox"), 0o555)
        self.addCleanup(lambda: os.path.exists(self.work) and os.chmod(os.path.join(self.work, "inbox"), 0o755))
        r = sd.execute(self.plan(sess=False))
        self.assertEqual(r.failed, [])
        self.assertFalse(os.path.exists(self.work))

    def test_an_item_moved_outside_its_folder_is_refused(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        open(os.path.join(outside, "keep"), "w").write("x")
        p = self.plan(sess=False)
        p.items[0].path = outside     # something swapped the path between the preview and the delete
        r = sd.execute(p)
        self.assertEqual(len(r.failed), 1)
        self.assertTrue(os.path.exists(os.path.join(outside, "keep")))

    def test_a_file_swapped_for_a_link_is_refused(self):
        jsonl = self.session_file()
        p = self.plan()
        precious = os.path.join(self.tmp, "precious.txt")
        open(precious, "w").write("keep me")
        os.remove(jsonl)
        os.symlink(precious, jsonl)
        r = sd.execute(p)
        self.assertTrue(os.path.exists(precious))
        self.assertTrue(any("Claude's conversation" in f for f in r.failed))

    def test_one_failure_does_not_stop_the_rest(self):
        jsonl = self.session_file()
        p = self.plan()
        real = sd._remove

        def flaky(item):
            if item.kind == "workspace":
                raise OSError("busy")
            real(item)
        with mock.patch.object(sd, "_remove", flaky):
            r = sd.execute(p)
        self.assertEqual(len(r.failed), 1)
        self.assertFalse(os.path.exists(jsonl))
        self.assertTrue(os.path.exists(self.work))

    def test_history_that_changes_mid_rewrite_is_not_replaced(self):
        self.session_file()
        hist = self.history([json.dumps({"sessionId": SID}) + "\n", json.dumps({"sessionId": OTHER}) + "\n"])
        p = self.plan()
        real = shutil.copymode

        def append_then_copy(src, dst):
            with open(hist, "a") as f:
                f.write(json.dumps({"sessionId": OTHER, "late": True}) + "\n")
            real(src, dst)
        with mock.patch.object(sd.shutil, "copymode", append_then_copy):
            r = sd.execute(p)
        self.assertTrue(any("prompt history" in f for f in r.failed))
        text = open(hist).read()
        self.assertIn('"late": true', text)
        self.assertIn(SID, text)               # untouched
        self.assertFalse(os.path.exists(hist + ".wc-delete.tmp"))

    def test_a_huge_history_is_left_alone(self):
        self.session_file()
        hist = self.history([json.dumps({"sessionId": SID}) + "\n"])
        with mock.patch.object(sd, "HISTORY_MAX", 5):
            p = self.plan()
        self.assertEqual(p.history_lines, 0)
        self.assertTrue(any("too big" in n for n in p.notes))
        self.assertIn(SID, open(hist).read())

    def test_media_results_are_counted(self):
        p = self.plan(sess=False, media=["a", "b", "c", "d"])
        outcomes = {"a": "deleted", "b": "gone", "c": "failed", "d": "weird"}
        r = sd.execute(p, delete_media=lambda m: outcomes[m])
        self.assertEqual(r.media, {"deleted": 1, "gone": 1, "failed": 2})
        self.assertEqual(r.media_done, ["a", "b"])

    def test_media_is_untouched_without_a_deleter(self):
        p = self.plan(sess=False, media=["a"])
        r = sd.execute(p)
        self.assertEqual(r.media, {"deleted": 0, "gone": 0, "failed": 0})


class SummaryTests(Base):
    def test_summary_is_short_and_plain(self):
        self.session_file()
        p = self.plan(media=["a", "b"])
        r = sd.execute(p, delete_media=lambda m: "deleted" if m == "a" else "failed")
        text = sd.summary(p, r)
        self.assertIn("Deleted:", text)
        self.assertIn("WhatsApp files: 1 of 2 removed; 1 could not be", text)
        self.assertIn("30 days", text)
        self.assertNotIn("secret question", text)

    def test_human_size(self):
        self.assertEqual(sd.human_size(10), "1 KB")
        self.assertEqual(sd.human_size(5 * 1048576), "5.0 MB")


if __name__ == "__main__":
    unittest.main()
