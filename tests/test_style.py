import os
import tempfile
import unittest
from unittest import mock

from tests.test_bot import FakeClient, FakeRouter, msg, upd
from tests.test_whatsapp import FakeHttp
from whatsclaw import commands
from whatsclaw.bot import Bot
from whatsclaw.prompt import PERSONA, build_system
from whatsclaw.state import State
from whatsclaw.style import FORMAT, VOICE, split_message, to_whatsapp
from whatsclaw.whatsapp import AgentClient


class ConvertTests(unittest.TestCase):
    def test_bold_and_strike_and_underscore_bold(self):
        self.assertEqual(to_whatsapp("a **b** c __d__ e ~~f~~ g ***h***"), "a *b* c *d* e ~f~ g *h*")

    def test_whatsapp_styling_is_left_alone(self):
        text = "*bold* _italic_ ~strike~ `code`"
        self.assertEqual(to_whatsapp(text), text)

    def test_headings_become_bold_lines_with_air_around_them(self):
        self.assertEqual(to_whatsapp("intro\n## The plan ##\n- a"), "intro\n\n*The plan*\n- a")
        self.assertEqual(to_whatsapp("# **Big** title"), "*Big title*")

    def test_lists(self):
        self.assertEqual(to_whatsapp("* a\n+ b\n• c\n  * nested\n1) x\n2) y"),
                         "- a\n- b\n- c\n  - nested\n1. x\n2. y")

    def test_task_list(self):
        self.assertEqual(to_whatsapp("- [ ] open\n- [x] done"), "- ⬜ open\n- ✅ done".replace("⬜", "\N{WHITE LARGE SQUARE}"))

    def test_quote_needs_its_space(self):
        self.assertEqual(to_whatsapp(">tight\n> fine"), "> tight\n> fine")

    def test_links_and_images(self):
        self.assertEqual(to_whatsapp("see [the docs](https://x.io/a) now"), "see the docs (https://x.io/a) now")
        self.assertEqual(to_whatsapp("[https://y.io](https://y.io)"), "https://y.io")
        self.assertEqual(to_whatsapp("![chart](https://x.io/c.png)"), "https://x.io/c.png")
        self.assertEqual(to_whatsapp('[t](https://x.io "title")'), "t (https://x.io)")

    def test_rules_are_dropped(self):
        self.assertEqual(to_whatsapp("a\n\n---\n\nb\n***\nc"), "a\n\nb\n\nc")

    def test_two_column_table_becomes_bullets(self):
        md = "| Mode | What it does |\n|---|---|\n| `+chat` | no tools |\n| plan | plan first |"
        self.assertEqual(to_whatsapp(md), "- `+chat`: no tools\n- *plan*: plan first")

    def test_wide_table_becomes_small_blocks(self):
        md = "| Name | Size | Speed |\n| --- | :-: | --- |\n| A | big | fast |\n| B | small |  |"
        self.assertEqual(to_whatsapp(md), "*A*\n- Size: big\n- Speed: fast\n\n*B*\n- Size: small")

    def test_a_pipe_line_without_separator_is_not_a_table(self):
        self.assertEqual(to_whatsapp("| just | text |"), "| just | text |")

    def test_code_is_never_touched(self):
        md = "Use `a ** b` and **this**\n\n```python\nx = **y**\n# not a heading\n- [ ] no\n```\nend"
        out = to_whatsapp(md)
        self.assertIn("`a ** b`", out)
        self.assertIn("*this*", out)
        self.assertIn("```\nx = **y**\n# not a heading\n- [ ] no\n```", out)  # language tag dropped, body intact
        self.assertNotIn("python", out)

    def test_unclosed_code_block_is_closed(self):
        self.assertEqual(to_whatsapp("```\nprint(1)"), "```\nprint(1)\n```")

    def test_math_and_stray_stars_are_not_bold(self):
        text = "2 ** 3 = 8 and a * b"
        self.assertEqual(to_whatsapp(text), text)

    def test_line_breaks_and_blank_lines_are_tidied(self):
        self.assertEqual(to_whatsapp("a   \r\n\r\n\r\n\r\nb<br>c\n\n"), "a\n\nb\nc")

    def test_empty_and_none(self):
        self.assertEqual(to_whatsapp(""), "")
        self.assertIsNone(to_whatsapp(None))

    def test_running_it_twice_changes_nothing(self):
        samples = [
            "# T\n**b** and *c*\n| a | b |\n|---|---|\n| 1 | 2 |\n---\n* x\n1) y\n[l](https://z.io)\n```js\n**k**\n```",
            "plain text only", "- [x] done\n> q\n\n\n\nend", "***all*** __of__ ~~it~~",
        ]
        for text in samples:
            once = to_whatsapp(text)
            self.assertEqual(to_whatsapp(once), once, text)

    def test_the_messages_this_program_writes_itself_are_not_changed(self):
        for text in (commands.whatsapp_help(), commands.modes_help(), commands.files_help(),
                     commands.chat_help(), commands.backends_help()):
            self.assertEqual(to_whatsapp(text), text)


class SplitTests(unittest.TestCase):
    def test_a_short_message_is_one_piece(self):
        self.assertEqual(split_message("hello", 100), ["hello"])
        self.assertEqual(split_message("", 100), [""])

    def test_cuts_between_paragraphs_not_inside_them(self):
        paras = [f"Paragraph {i} " + " ".join(["word"] * 20) for i in range(12)]
        parts = split_message("\n\n".join(paras), 500)
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertLessEqual(len(part), 500)
        self.assertEqual("\n\n".join(parts), "\n\n".join(p.strip() for p in paras))

    def test_nothing_is_lost_and_nothing_is_too_long(self):
        text = "\n".join(f"line {i} " + "x" * (i % 37) for i in range(400))
        parts = split_message(text, 300)
        self.assertTrue(all(len(p) <= 300 for p in parts))
        self.assertEqual("".join("".join(p.split()) for p in parts), "".join(text.split()))

    def test_a_long_line_is_cut_at_a_space(self):
        text = " ".join(["word"] * 200)
        parts = split_message(text, 100)
        self.assertTrue(all(len(p) <= 100 for p in parts))
        self.assertTrue(all(p.split()[0] == "word" and p.split()[-1] == "word" for p in parts))
        self.assertEqual(" ".join(parts).split(), text.split())

    def test_a_word_longer_than_the_limit_is_cut_at_the_limit(self):
        parts = split_message("x" * 1000, 100)
        self.assertTrue(all(len(p) <= 100 for p in parts))
        self.assertEqual("".join(parts), "x" * 1000)

    def test_a_code_block_cut_in_two_is_closed_and_reopened(self):
        text = "intro\n\n```\n" + "\n".join(f"row {i}" for i in range(100)) + "\n```\n\ndone"
        parts = split_message(text, 200)
        self.assertGreater(len(parts), 2)
        for part in parts:
            self.assertLessEqual(len(part), 200)
            self.assertEqual(part.count("```") % 2, 0, part)  # every piece has balanced fences
        self.assertTrue(parts[-1].endswith("done"))

    def test_blank_lines_inside_code_do_not_split_it(self):
        code = "```\na\n\n\nb\n```"
        parts = split_message("x" * 150 + "\n\n" + code, 200)
        self.assertIn(code, parts[-1])

    def test_default_limit_matches_whatsapp(self):
        parts = split_message("para\n\n" * 3000)
        self.assertTrue(all(len(p) <= 4000 for p in parts))


class PromptTests(unittest.TestCase):
    def test_default_prompt_carries_voice_and_format(self):
        s = build_system()
        self.assertIn(PERSONA, s)
        self.assertIn(FORMAT, s)

    def test_a_custom_persona_replaces_the_voice_but_keeps_the_formatting_rules(self):
        s = build_system("You edit docs.")
        self.assertNotIn(VOICE.strip(), s)
        self.assertIn(FORMAT, s)

    def test_the_rules_the_user_asked_for_are_in_the_prompt(self):
        s = build_system()
        for needle in ("real-life story", "plain words", "Reply 1, 2 or 3", "yes or no", "voice note",
                       "Never use # headings", "bare URL", "ONE question"):
            self.assertIn(needle, s)

    def test_prompt_stays_small(self):
        self.assertLess(len(VOICE) + len(FORMAT), 2200)  # paid for on every message


class SendTests(unittest.TestCase):
    def test_send_text_cuts_long_replies_between_paragraphs(self):
        http = FakeHttp()
        text = "\n\n".join(f"Paragraph {i}: " + "word " * 150 for i in range(20))
        with mock.patch("whatsclaw.whatsapp.time.sleep"):
            AgentClient("T", session=http).send_text("user:1", text)
        bodies = [kw["json"]["text"]["body"] for _, _, kw in http.calls]
        self.assertGreater(len(bodies), 1)
        self.assertTrue(all(len(b) <= 4000 for b in bodies))
        self.assertTrue(all(b.startswith("Paragraph") for b in bodies))  # never starts mid-sentence


class DeliverTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.client = FakeClient()

    def tearDown(self):
        self.dir.cleanup()

    def bot(self):
        return Bot(self.client, FakeRouter(), State(os.path.join(self.dir.name, "s.json")),
                   os.path.join(self.dir.name, "stage"), max_age=900, now=lambda: 1010, typing_every=3600)

    def test_model_markdown_is_fixed_before_it_is_sent(self):
        from whatsclaw.router import Reply
        self.bot().deliver("user:1", Reply("## Title\n**hi** [x](https://y.io)"))
        self.assertEqual(self.client.sent, [("user:1", "*Title*\n*hi* x (https://y.io)")])

    def test_a_normal_reply_still_goes_out(self):
        self.bot().process(upd(msg("a", "hi")))
        self.assertEqual(self.client.sent, [("user:1", "re:hi")])

    def test_a_voice_note_reply_keeps_its_you_said_line(self):
        b = self.bot()
        from whatsclaw.router import Reply
        b.deliver("user:1", Reply("**ok**"), heard="do it")
        self.assertEqual(self.client.sent[0][1], '\U0001F399 You said: "do it"\n\n*ok*')


class FilesKeepTheirContentTests(unittest.TestCase):
    def test_only_the_chat_text_is_converted_never_a_saved_file(self):
        from whatsclaw.outbound import materialize
        raw = ('Here it is.\n\n**Short:** Rust is fastest.\n\n<file name="Compare.md">\n## Comparison\n\n'
               '| Language | Speed |\n|---|---|\n| **Rust** | **Fast** |\n</file>')
        with tempfile.TemporaryDirectory() as d:
            text, files = materialize(raw, d)
            self.assertEqual(to_whatsapp(text), "Here it is.\n\n*Short:* Rust is fastest.")
            self.assertIn("| **Rust** | **Fast** |", open(files[0].path).read())


if __name__ == "__main__":
    unittest.main()
