import json
import os
import tempfile
import time
import unittest

from whatsclaw import claude_sessions as cs

A = "11111111-aaaa-4bbb-8ccc-000000000001"
B = "11111111-bbbb-4bbb-8ccc-000000000002"
C = "22222222-cccc-4bbb-8ccc-000000000003"


def line(kind, text=None, **extra):
    d = {"type": kind, **extra}
    if text is not None:
        d["message"] = {"role": kind, "content": text}
    return json.dumps(d)


class Root(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.dir.name, "projects")
        os.makedirs(self.root)

    def tearDown(self):
        self.dir.cleanup()

    def session(self, folder, sid, lines, age=0):
        d = os.path.join(self.root, folder)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, sid + ".jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        t = time.time() - age
        os.utime(path, (t, t))
        return path


class FindTests(Root):
    def test_finds_a_whole_id_or_the_start_of_one(self):
        self.session("-Users-me-app", A, [line("user", "hi")])
        self.assertEqual([s.id for s in cs.find(A, self.root)], [A])
        self.assertEqual([s.id for s in cs.find(A[:8], self.root)], [A])
        self.assertEqual([s.id for s in cs.find(A.upper(), self.root)], [A])
        self.assertEqual([s.id for s in cs.find("  " + A[:8] + "  ", self.root)], [A])  # spaces around it are trimmed

    def test_a_short_or_odd_text_is_not_an_id(self):
        self.session("-p", A, [line("user", "hi")])
        for text in ("", "1111111", "../../etc/passwd", "11111111/../x", "zzzzzzzz", "work", "11111111 22", A + "x"):
            self.assertEqual(cs.find(text, self.root), [], text)

    def test_several_matches_come_back_newest_first(self):
        self.session("-p", A, [line("user", "old")], age=500)
        self.session("-q", B, [line("user", "new")], age=5)
        self.assertEqual([s.id for s in cs.find("11111111", self.root)], [B, A])

    def test_only_uuid_named_jsonl_files_count(self):
        self.session("-p", "not-an-id", [line("user", "x")])
        open(os.path.join(self.root, "-p", A + ".txt"), "w").close()
        self.assertEqual(cs.find("11111111", self.root), [])

    def test_a_missing_folder_is_just_empty(self):
        self.assertEqual(cs.find(A, os.path.join(self.dir.name, "nothing")), [])
        self.assertEqual(cs.recent(os.path.join(self.dir.name, "nothing")), [])

    def test_links_are_ignored(self):
        real = self.session("-p", A, [line("user", "hi")])
        outside = os.path.join(self.dir.name, "outside")
        os.makedirs(outside)
        try:
            os.symlink(real, os.path.join(self.root, "-p", B + ".jsonl"))
            os.symlink(outside, os.path.join(self.root, "-linked"))
        except (OSError, NotImplementedError):
            self.skipTest("this system can't make symbolic links")
        self.session_in_outside = os.path.join(outside, C + ".jsonl")
        with open(self.session_in_outside, "w") as f:
            f.write(line("user", "secret") + "\n")
        self.assertEqual(cs.find(B, self.root), [])
        self.assertEqual(cs.find(C, self.root), [])
        self.assertEqual([s.id for s in cs.recent(self.root)], [A])

    def test_recent_lists_the_newest_and_skips_empty_files(self):
        self.session("-p", A, [line("user", "old")], age=900)
        self.session("-p", B, [line("user", "new")], age=10)
        open(os.path.join(self.root, "-p", C + ".jsonl"), "w").close()
        self.assertEqual([s.id for s in cs.recent(self.root)], [B, A])
        self.assertEqual([s.id for s in cs.recent(self.root, 1)], [B])


class DescribeTests(Root):
    def describe(self, lines, **kw):
        self.session("-Users-me-shop", A, lines)
        return cs.describe(cs.find(A, self.root)[0], **kw)

    def test_reads_the_last_question_answer_title_and_folder(self):
        d = self.describe([
            line("user", "first question", cwd="/Users/me/shop"),
            line("assistant", [{"type": "text", "text": "first answer"}], cwd="/Users/me/shop"),
            line("user", "fix the cart total", cwd="/Users/me/shop"),
            line("assistant", [{"type": "tool_use", "name": "Bash"}], cwd="/Users/me/shop"),
            line("assistant", [{"type": "text", "text": "Done: the total now adds tax."}], cwd="/Users/me/shop"),
            json.dumps({"type": "ai-title", "aiTitle": "Cart total fix"}),
        ])
        self.assertEqual(d["last_user"], "fix the cart total")
        self.assertEqual(d["last_assistant"], "Done: the total now adds tax.")
        self.assertEqual(d["title"], "Cart total fix")
        self.assertEqual(d["folder"], "shop")

    def test_a_custom_title_beats_the_automatic_one(self):
        d = self.describe([line("user", "hi"), json.dumps({"type": "custom-title", "customTitle": "My name"}),
                           json.dumps({"type": "ai-title", "aiTitle": "Auto"})])
        self.assertEqual(d["title"], "My name")

    def test_tool_results_helper_messages_and_side_chats_are_not_the_last_question(self):
        d = self.describe([
            line("user", "the real question"),
            line("user", [{"type": "tool_result", "content": "output"}]),
            line("user", "<system-reminder>ignore me</system-reminder>"),
            line("user", "helper note", isMeta=True),
            line("user", "side chat", isSidechain=True),
            line("user", "summary of earlier", isCompactSummary=True),
        ])
        self.assertEqual(d["last_user"], "the real question")

    def test_keys_in_the_recap_are_masked(self):
        d = self.describe([
            line("user", "my key is sk-ant-oat01-" + "abcdefgh" * 4 + " please store it"),
            line("assistant", [{"type": "text", "text": "I won't. AKIA" + "ABCDEFGHIJKLMNOP" + " and token: hunter2xyz"}]),
        ])
        self.assertNotIn("abcdefgh", d["last_user"])
        self.assertIn("[hidden]", d["last_user"])
        self.assertNotIn("AKIAABCDEFGHIJKLMNOP", d["last_assistant"])
        self.assertNotIn("hunter2xyz", d["last_assistant"])

    def test_long_text_is_cut_and_tidied(self):
        d = self.describe([line("user", "word  \n\n " * 200)])
        self.assertLessEqual(len(d["last_user"]), cs.RECAP_CHARS)
        self.assertTrue(d["last_user"].endswith("…"))
        self.assertNotIn("\n", d["last_user"])

    def test_only_the_end_of_a_huge_file_is_read_and_a_cut_line_is_skipped(self):
        big = [line("user", "early question")] + [json.dumps({"type": "api-request-blob", "x": "y" * 2000})] * 400
        big += [line("user", "the latest question")]
        d = self.describe(big, limit=100_000)
        self.assertEqual(d["last_user"], "the latest question")

    def test_garbage_lines_and_odd_shapes_do_not_break_it(self):
        d = self.describe(["not json", "[1, 2]", "null", json.dumps({"type": "user", "message": "text"}),
                           json.dumps({"type": "user", "message": {"content": 5}}), line("user", "ok question")])
        self.assertEqual(d["last_user"], "ok question")
        empty = self.describe([""])
        self.assertEqual(empty, {"title": "", "folder": "", "last_user": "", "last_assistant": ""})

    def test_a_file_that_vanished_reads_as_empty(self):
        path = self.session("-p", B, [line("user", "x")])
        info = cs.find(B, self.root)[0]
        os.remove(path)
        self.assertEqual(cs.describe(info)["last_user"], "")

    def test_a_big_file_is_marked_long(self):
        self.assertFalse(cs.is_long(cs.Info(A, "p", 0, 1000)))
        self.assertTrue(cs.is_long(cs.Info(A, "p", 0, cs.LONG_BYTES)))


class SmallHelpers(unittest.TestCase):
    def test_uuid_and_id_shapes(self):
        self.assertTrue(cs.is_uuid(A))
        self.assertFalse(cs.is_uuid(A[:20]))
        self.assertTrue(cs.looks_like_id(A[:8]))
        self.assertFalse(cs.looks_like_id("work"))

    def test_projects_root_follows_claude_config_dir(self):
        self.assertEqual(cs.projects_root({"CLAUDE_CONFIG_DIR": "/x/y"}), os.path.join("/x/y", "projects"))
        self.assertTrue(cs.projects_root({}).endswith(os.path.join(".claude", "projects")))

    def test_mask_leaves_ordinary_text_alone(self):
        self.assertEqual(cs.mask("plain words, a token of thanks"), "plain words, a token of thanks")


if __name__ == "__main__":
    unittest.main()
