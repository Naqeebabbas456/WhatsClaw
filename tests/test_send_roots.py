import os
import shutil
import tempfile
import unittest

from whatsclaw import sendfiles
from whatsclaw.config import ConfigError, parse_config


def agent(**kw):
    return parse_config({"agent": [{"name": "a", "token_env": "T", **kw}]}).agents[0]


class ConfigTests(unittest.TestCase):
    def test_default_is_unset_and_a_list_or_empty_list_is_kept(self):
        self.assertIsNone(agent().send_roots)
        self.assertEqual(agent(send_roots=["~/Desktop", "/data"]).send_roots, ["~/Desktop", "/data"])
        self.assertEqual(agent(send_roots=[]).send_roots, [])

    def test_defaults_section_is_inherited_and_an_agent_can_override(self):
        cfg = parse_config({"defaults": {"send_roots": ["~/Work"]},
                            "agent": [{"name": "a", "token_env": "T"}, {"name": "b", "token_env": "U", "send_roots": []}]})
        self.assertEqual(cfg.agent("a").send_roots, ["~/Work"])
        self.assertEqual(cfg.agent("b").send_roots, [])

    def test_bad_values_are_explained(self):
        for bad in ("~/Desktop", [1], [""], {"a": 1}):
            with self.assertRaises(ConfigError) as ctx:
                agent(send_roots=bad)
            self.assertIn("send_roots", str(ctx.exception))


class RootsTests(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.desk = os.path.join(self.d, "Desktop")
        self.other = os.path.join(self.d, "Elsewhere")
        for folder in (self.desk, self.other):
            os.makedirs(folder)

    def make(self, folder, name, data=b"x"):
        path = os.path.join(folder, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_inside_an_allowed_folder_is_ok_including_subfolders(self):
        p = self.make(self.desk, "bd cv/CV.pdf")
        self.assertEqual(sendfiles.check(p, roots=[self.desk]), (p, None))

    def test_outside_is_refused_with_the_hint(self):
        p = self.make(self.other, "a.txt")
        real, why = sendfiles.check(p, roots=[self.desk], hint="Run whatsclaw allow-send dev to send from anywhere.")
        self.assertIsNone(real)
        self.assertIn("isn't in an allowed folder (Desktop)", why)
        self.assertIn("whatsclaw allow-send dev", why)

    def test_no_roots_means_anywhere_and_an_empty_list_means_nowhere(self):
        p = self.make(self.other, "a.txt")
        self.assertEqual(sendfiles.check(p, roots=None), (p, None))
        self.assertIn("no folders", sendfiles.check(p, roots=[])[1])

    def test_a_folder_with_a_similar_name_is_not_inside(self):
        p = self.make(self.desk + "-old", "a.txt")
        self.assertIsNone(sendfiles.check(p, roots=[self.desk])[0])

    @unittest.skipIf(os.name == "nt", "symlinks need extra rights on Windows")
    def test_a_link_out_of_an_allowed_folder_is_refused(self):
        target = self.make(self.other, "secret-ish.txt")
        link = os.path.join(self.desk, "innocent.txt")
        os.symlink(target, link)
        self.assertIsNone(sendfiles.check(link, roots=[self.desk])[0])

    def test_dot_dot_cannot_climb_out(self):
        p = self.make(self.other, "a.txt")
        sneaky = os.path.join(self.desk, "..", "Elsewhere", "a.txt")
        self.assertIsNone(sendfiles.check(sneaky, roots=[self.desk])[0])

    def test_the_never_sent_list_still_applies_inside_an_allowed_folder(self):
        p = self.make(self.desk, ".ssh/id_rsa")
        self.assertIn("won't send", sendfiles.check(p, roots=[self.desk])[1])
        e = self.make(self.desk, "proj/.env")
        self.assertIn("won't send", sendfiles.check(e, roots=[self.desk])[1])

    def test_expand_roots_keeps_real_folders_only(self):
        self.assertEqual(sendfiles.expand_roots([self.desk, os.path.join(self.d, "nope"), self.desk]), [self.desk])
        self.assertEqual(sendfiles.expand_roots([]), [])
        self.assertIsInstance(sendfiles.expand_roots(None), list)  # the default three, whichever exist here


if __name__ == "__main__":
    unittest.main()
