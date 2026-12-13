"""REVIEW.md stays a rule file: every rule has a unique ID and paths, each path glob matches a tracked
file, and each test it names exists. Offline, standard library only.

    python3 tests/test_review_rules.py
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "REVIEW.md"
ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*-[0-9]+")
CODE = re.compile(r"`([^`]+)`")


def parse(text):
    """[{id, line, paths, tests, check}] from '### <id>' headings with '- paths:' / '- tests:' lines."""
    rules, rule = [], None
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("## ") or line.startswith("# "):
            rule = None
        elif line.startswith("### "):
            rule = dict(id=line[4:].strip(), line=number, paths=None, tests=[], check="")
            rules.append(rule)
        elif rule is None:
            continue
        elif line.startswith("- paths:"):
            rule["paths"] = CODE.findall(line)
        elif line.startswith("- tests:"):
            rule["tests"] = CODE.findall(line)
        elif line.strip():
            rule["check"] += line.strip() + " "
    return rules


def glob_regex(pattern):
    """A path glob: '**' crosses folders, '*' and '?' stay within one, a trailing '/' means below it."""
    if pattern.endswith("/"):
        pattern += "**"
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def tracked_files():
    try:
        listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [line for line in listed.splitlines() if line]
    except (OSError, subprocess.CalledProcessError):       # an exported tree without git
        return [str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]


class ReviewRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = parse(REVIEW.read_text())
        cls.files = tracked_files()

    def test_there_are_rules(self):
        self.assertGreater(len(self.rules), 50)

    def test_every_rule_has_an_id_paths_and_a_check(self):
        for rule in self.rules:
            with self.subTest(rule=rule["id"], line=rule["line"]):
                self.assertRegex(rule["id"], ID.pattern + r"\Z", "an ID is <area>-<number>, e.g. ui-sleep-1")
                self.assertTrue(rule["paths"], "a rule needs a '- paths:' line with backticked globs")
                self.assertTrue(rule["check"].strip(), "a rule needs its check")

    def test_ids_are_unique(self):
        seen = {}
        for rule in self.rules:
            with self.subTest(rule=rule["id"]):
                self.assertNotIn(rule["id"], seen, f"line {rule['line']} reuses the ID of line {seen.get(rule['id'])}")
                seen[rule["id"]] = rule["line"]

    def test_every_path_glob_matches_a_tracked_file(self):
        for rule in self.rules:
            for pattern in rule["paths"] or ():
                with self.subTest(rule=rule["id"], glob=pattern):
                    regex = glob_regex(pattern)
                    self.assertTrue(any(regex.match(f) for f in self.files), f"{pattern} matches no tracked file")

    def test_every_named_test_exists(self):
        for rule in self.rules:
            for test in rule["tests"]:
                with self.subTest(rule=rule["id"], test=test):
                    self.assertTrue((ROOT / test).is_file(), f"{test} does not exist")

    def test_glob_rules(self):
        regex = glob_regex
        self.assertTrue(regex("badge_scripts/lib/*.lua").match("badge_scripts/lib/ui.lua"))
        self.assertFalse(regex("firmware/*.c").match("firmware/ear-voice/main.c"))
        self.assertTrue(regex("firmware/**").match("firmware/ear-voice/main/main.c"))
        self.assertTrue(regex("firmware/**/CMakeLists.txt").match("firmware/CMakeLists.txt"))
        self.assertTrue(regex("tests/").match("tests/run_suite.py"))
        self.assertTrue(regex("**").match("README.md"))


if __name__ == "__main__":
    sys.exit(not unittest.main(exit=False).result.wasSuccessful())
