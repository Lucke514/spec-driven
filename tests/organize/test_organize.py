#!/usr/bin/env python3
"""Tests for scripts/organize.py. Run: python3 tests/organize/test_organize.py"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts", "organize.py")
ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
           GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_GLOBAL=os.devnull)


def spec(status, extra=""):
    return "<!-- Status enum: draft | implemented -->\n\n# Spec\n\n> Status: %s\n> Owner: ana\n\n%s\n" % (status, extra)


def tasks(box=" ", owner="—", note="Done"):
    return ("<!--\n- [x] Done\n- **Owner**: example\n-->\n# Tasks\n\n> Status: approved\n\n"
            "## T1 — One\n\n- [%s] %s\n- **Owner**: %s\n- **Notes**: —\n" % (box, note, owner))


class Organize(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)

    def put(self, files):
        for path, text in files.items():
            full = os.path.join(self.root, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)

    def git(self, *args):
        result = subprocess.run(["git", "-C", self.root, *args], capture_output=True, text=True, env=ENV)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def commit(self):
        if not os.path.isdir(os.path.join(self.root, ".git")):
            self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def run_script(self, *args, code=0):
        result = subprocess.run([sys.executable, SCRIPT, "--root", self.root, *args],
                                capture_output=True, text=True, env=ENV)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def text(self, path):
        with open(os.path.join(self.root, path), encoding="utf-8", newline="") as fh:
            return fh.read()

    def assertAt(self, *paths):
        for path in paths:
            self.assertTrue(os.path.exists(os.path.join(self.root, path)), path)

    def test_each_status_goes_to_its_folder(self):
        table = {
            "a-draft": (spec("draft"), None, "backlog"),
            "b-review": (spec("in-review"), None, "backlog"),
            "c-approved": (spec("approved"), tasks(), "backlog"),
            "d-pending": (spec("pending sign-off: security"), None, "backlog"),
            "e-ticked": (spec("approved"), tasks("x"), "in-progress"),
            "f-claimed": (spec("approved"), tasks(owner="ana, since 2026-01-02"), "in-progress"),
            "g-amended": (spec("in-review"), tasks("x"), "in-progress"),
            "h-rollout": (spec("implemented — rollout in progress, stage 2"), tasks("x"), "in-progress"),
            "i-blocked": (spec("implemented"), tasks("!", note="Blocked — 2026-01-02, run it"), "in-progress"),
            "j-done": (spec("implemented"), tasks("x"), "archive"),
            "k-dated": (spec("implemented (2026-01-02)"), None, "archive"),
            "l-deferred": (spec("implemented"), tasks(">", note="Deferred — 2026-01-02, owner ana"), "archive"),
            "m-superseded": (spec("superseded by specs/j-done"), None, "archive"),
            "n-abandoned": (spec("**abandoned**"), None, "archive"),
            "o-small": (spec("approved", tasks("x")), None, "in-progress"),
            "p-old-format": (spec("draft  <!-- draft | implemented -->"), None, "backlog"),
        }
        for slug, (body, work, _) in table.items():
            self.put({"specs/%s/spec.md" % slug: body})
            if work:
                self.put({"specs/%s/tasks.md" % slug: work})
        self.commit()
        self.run_script("--apply")
        for slug, (_, _, state) in table.items():
            self.assertAt("specs/%s/%s/spec.md" % (state, slug))

    def test_large_parent_follows_its_rows(self):
        head = "| Slug | Status |\n|---|---|\n"
        self.put({
            "specs/new/scope.md": head + "| a | pending |\n| b | deferred — 2026-01-02, owner ana |\n",
            "specs/open/scope.md": head + "| a | done |\n| b | pending |\n",
            "specs/closed/scope.md": head + "| a | done |\n| b | abandoned |\n",
            "specs/odd/scope.md": head + "| a | listo |\n",
        })
        self.commit()
        out = self.run_script("--apply")
        self.assertAt("specs/backlog/new", "specs/in-progress/open", "specs/archive/closed", "specs/odd")
        self.assertIn("specs/odd  [scope.md has a row", out)

    def test_preview_changes_nothing_and_second_run_is_a_no_op(self):
        self.put({"specs/a/spec.md": spec("draft"), "docs/a.md": "[a](../specs/a/)\n"})
        self.commit()
        out = self.run_script()
        self.assertIn("specs/a -> specs/backlog/a", out)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.run_script("--apply")
        self.commit()
        self.assertIn("Nothing to move", self.run_script("--apply"))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_history_survives(self):
        self.put({"specs/a/spec.md": spec("implemented", "text\n" * 20)})
        self.commit()
        self.run_script("--apply")
        self.commit()
        self.assertEqual(len(self.git("log", "--follow", "--format=%h", "--", "specs/archive/a/spec.md").split()), 2)

    def test_links(self):
        self.put({
            "specs/a/spec.md": spec("implemented", "\n".join([
                "- **R1** — x. — superseded by specs/b/spec.md",
                "[plan](./plan.md) [b](../b/spec.md#r1) [docs](../../docs/a.md) [web](https://x.y/specs/a/)",
                "[ref]: ../b/plan.md",
                "Verify: `npm test -- specs/a/fixtures` and `main:specs/a/spec.md`",
                "See `../b/spec.md` in code.",
            ])),
            "specs/a/plan.md": "x", "specs/b/plan.md": "x",
            "specs/b/spec.md": spec("draft", "[a](../a/spec.md) specs/abc specs/a-b specs/a.md"),
            "docs/a.md": "> Spec history: [../specs/a/](../specs/a/)\r\n[root](/specs/a/spec.md)\r\nSee specs/a.\r\n",
            ".github/CODEOWNERS": "/specs/a/ @ana\n",
        })
        self.commit()
        out = self.run_script("--apply")
        a = self.text("specs/archive/a/spec.md")
        self.assertIn("superseded by specs/backlog/b/spec.md", a)
        self.assertIn("[plan](./plan.md) [b](../../backlog/b/spec.md#r1) [docs](../../../docs/a.md)", a)
        self.assertIn("(https://x.y/specs/a/)", a)
        self.assertIn("[ref]: ../../backlog/b/plan.md", a)
        self.assertIn("`npm test -- specs/archive/a/fixtures` and `main:specs/a/spec.md`", a)
        self.assertIn("[a](../../archive/a/spec.md) specs/abc specs/a-b specs/a.md", self.text("specs/backlog/b/spec.md"))
        self.assertEqual(self.text("docs/a.md"),
                         "> Spec history: [../specs/archive/a/](../specs/archive/a/)\r\n"
                         "[root](/specs/archive/a/spec.md)\r\nSee specs/archive/a.\r\n")
        self.assertIn(".github/CODEOWNERS:1", out)
        self.assertIn("See `../b/spec.md` in code.", out)
        self.assertIn("this move broke: none", out)
        self.assertEqual(self.text(".github/CODEOWNERS"), "/specs/a/ @ana\n")

    def test_monorepo_packages_keep_their_own_links(self):
        for package, status in (("api", "implemented"), ("web", "draft")):
            self.put({
                "packages/%s/specs/pay/spec.md" % package: spec(status),
                "packages/%s/docs/pay.md" % package: "[s](../specs/pay/) `specs/pay/spec.md`\n",
            })
        self.put({"README.md": "packages/api/specs/pay/ and [web](packages/web/specs/pay/spec.md)\n",
                  "node_modules/x/specs/pay/spec.md": spec("draft"), "test/specs/unit/a.js": "x"})
        self.commit()
        self.run_script("--apply")
        self.assertEqual(self.text("packages/api/docs/pay.md"), "[s](../specs/archive/pay/) `specs/archive/pay/spec.md`\n")
        self.assertEqual(self.text("packages/web/docs/pay.md"), "[s](../specs/backlog/pay/) `specs/backlog/pay/spec.md`\n")
        self.assertEqual(self.text("README.md"),
                         "packages/api/specs/archive/pay/ and [web](packages/web/specs/backlog/pay/spec.md)\n")
        self.assertAt("node_modules/x/specs/pay/spec.md", "test/specs/unit/a.js")
        self.assertIn("more than one feature", self.run_script("--only", "pay", code=2))
        self.run_script("--apply", "--only", "packages/web/specs/pay", "--place", "packages/web/specs/pay=archive")
        self.assertAt("packages/web/specs/archive/pay/spec.md")

    def test_what_is_not_clear_is_listed_and_stays(self):
        self.put({
            "specs/no-status/spec.md": "# Spec\n",
            "specs/other-tool/spec.md": "**Status**: Draft\n",
            "specs/spanish/spec.md": spec("aprobada"),
            "specs/unsure/spec.md": spec("implemented, needs QA"),
            "specs/notes/ideas.md": "x",
            "specs/loose.md": "x",
            "specs/twice/spec.md": spec("draft"),
            "specs/archive/twice/spec.md": spec("implemented"),
            "specs/fine/spec.md": spec("draft"),
        })
        self.commit()
        out = self.run_script("--apply")
        for name in ("no-status", "other-tool", "spanish", "unsure", "notes", "loose.md", "twice"):
            self.assertAt("specs/" + name)
            self.assertIn("  specs/%s  [" % name, out)
        self.assertAt("specs/backlog/fine", "specs/archive/twice")
        self.run_script("--apply", "--place", "unsure=in-progress")
        self.assertAt("specs/in-progress/unsure")

    def test_lifecycle_moves(self):
        self.put({"specs/backlog/a/spec.md": spec("approved"), "specs/backlog/a/tasks.md": tasks(),
                  "docs/a.md": "[s](../specs/backlog/a/)\n", "specs/flat/spec.md": spec("draft")})
        self.commit()
        self.run_script("--apply", "--only", "a", "--place", "a=in-progress")
        self.assertEqual(self.text("docs/a.md"), "[s](../specs/in-progress/a/)\n")
        self.assertAt("specs/flat/spec.md")
        self.assertIn("Nothing to move", self.run_script("--apply", "--only", "a"))  # not claimed yet: it stays
        self.put({"specs/in-progress/a/spec.md": spec("implemented")})
        self.run_script("--apply", "--only", "a")
        self.assertEqual(self.text("docs/a.md"), "[s](../specs/archive/a/)\n")
        self.put({"specs/archive/a/spec.md": spec("in-review"), "specs/archive/a/tasks.md": tasks("x")})
        self.run_script("--apply", "--only", "a")
        self.assertAt("specs/in-progress/a/spec.md")

    def test_untracked_and_uncommitted_work_moves_too(self):
        self.put({"specs/a/spec.md": spec("draft"), "specs/ignored/spec.md": spec("draft"),
                  ".gitignore": "specs/ignored/\n"})
        self.commit()
        self.put({"specs/a/spec.md": spec("draft", "local edit"), "specs/a/notes.txt": "new",
                  "specs/new/spec.md": spec("draft")})
        out = self.run_script("--apply")
        self.assertIn("local edit", self.text("specs/backlog/a/spec.md"))
        self.assertAt("specs/backlog/a/notes.txt", "specs/backlog/new/spec.md", "specs/backlog/ignored/spec.md")
        self.assertIn("specs/backlog/a/spec.md", out.split("Already had uncommitted changes")[1])

    def test_without_git(self):
        self.put({"specs/a/spec.md": spec("implemented"), "docs/a.md": "[s](../specs/a/)\n"})
        self.run_script("--apply")
        self.assertEqual(self.text("docs/a.md"), "[s](../specs/archive/a/)\n")

    def test_a_failure_puts_everything_back(self):
        self.put({"specs/a/spec.md": spec("draft"), "specs/b/spec.md": spec("implemented"),
                  "docs/a.md": "[a](../specs/a/)\n"})
        self.commit()
        self.put({"docs/a.md": "[a](../specs/a/) mine\n"})
        before = self.git("status", "--porcelain")
        sys.path.insert(0, os.path.dirname(SCRIPT))
        import organize
        real_move, real_write = organize.move, organize.write

        def fail_move(root, old, new):
            if new.endswith("archive/b"):
                raise KeyboardInterrupt
            real_move(root, old, new)

        def fail_write(path, data):
            if b"specs/backlog" in data:
                raise OSError("disk full")
            real_write(path, data)

        for name, fake in (("move", fail_move), ("write", fail_write)):
            setattr(organize, name, fake)
            features, _ = organize.discover(self.root)
            with self.assertRaises(organize.Failed) as caught:
                organize.apply(self.root, organize.Plan(self.root, features))
            organize.move, organize.write = real_move, real_write
            self.assertIn("Everything was put back", str(caught.exception))
            self.assertAt("specs/a/spec.md", "specs/b/spec.md")
            self.assertEqual(self.text("docs/a.md"), "[a](../specs/a/) mine\n")
            self.assertEqual(self.git("status", "--porcelain"), before)
            self.assertEqual(sorted(os.listdir(os.path.join(self.root, "specs"))), ["a", "b"])

    def test_moves_and_fixes_are_staged_but_not_the_users_own_edits(self):
        self.put({"specs/a/spec.md": spec("draft"), "docs/a.md": "[a](../specs/a/)\n", "docs/b.md": "specs/a\n"})
        self.commit()
        self.put({"docs/b.md": "specs/a and mine\n"})
        self.run_script("--apply")
        self.assertEqual(self.git("status", "--porcelain").splitlines(),
                         ["M  docs/a.md", " M docs/b.md", "R  specs/a/spec.md -> specs/backlog/a/spec.md"])

    def test_text_that_is_not_a_live_path_is_left_alone(self):
        notes = ("<https://dev.azure.com/o/_git/r?path=/specs/a/spec.md&v=1> https://github.com/o/specs/a\n"
                 "${API}/specs/a ~/specs/a\n"
                 "renamed `specs/a/` to `specs/archive/a/`\n"
                 "```\n$ git mv specs/a specs/archive/a\n$ ls specs/a [x](../specs/a/)\n```\n")
        self.put({"specs/a/spec.md": spec("implemented"), "docs/notes.md": notes,
                  "packages/api/specs/a/login.spec.ts": "x", "packages/api/README.md": "jest specs/a/login.spec.ts\n",
                  "docs/latin.md": "x", ".claude/skills/spec-driven/README.md": "specs/a"})
        with open(os.path.join(self.root, "docs/latin.md"), "wb") as fh:
            fh.write("año specs/a/spec.md".encode("latin-1"))
        self.commit()
        out = self.run_script("--apply")
        self.assertEqual(self.text("docs/notes.md"), notes)
        self.assertEqual(self.text(".claude/skills/spec-driven/README.md"), "specs/a")
        self.assertEqual(self.text("packages/api/README.md"), "jest specs/a/login.spec.ts\n")
        for line in ("docs/notes.md:1 ", "docs/notes.md:3 ", "docs/notes.md:6 ", "docs/latin.md  names"):
            self.assertIn(line, out)

    def test_unusual_links(self):
        self.put({
            "specs/autenticación/spec.md": spec("implemented", "[out](../../../sibling/README.md)"),
            "specs/my feature/spec.md": spec("draft"),
            "docs/a.md": "[a](../specs/autenticaci%C3%B3n/spec.md) [b](<../specs/my feature/spec.md> \"t\")\n",
        })
        os.symlink("../specs/my feature/spec.md", os.path.join(self.root, "docs/current.md"))
        self.commit()
        out = self.run_script("--apply")
        self.assertEqual(self.text("docs/a.md"), "[a](../specs/archive/autenticaci%C3%B3n/spec.md) "
                                                 "[b](<../specs/backlog/my feature/spec.md> \"t\")\n")
        self.assertIn("[out](../../../../sibling/README.md)", self.text("specs/archive/autenticación/spec.md"))
        self.assertIn("docs/current.md  symlink", out)
        self.assertIn("this move broke: none", out)

    def test_odd_artifacts(self):
        blocked = "```npm test```\n\n" + tasks("!", note="Blocked — 2026-01-02, run it") + "```\nx\n```\n"
        self.put({
            "specs/fence/spec.md": spec("implemented"), "specs/fence/tasks.md": blocked,
            "specs/quoted/spec.md": "# Spec\n\n**Status**: approved\n\n## Notes\n\n> Status: abandoned\n",
            "specs/unowned/spec.md": spec("approved"), "specs/unowned/tasks.md": tasks(owner="— (unclaimed)"),
            "specs/part/spec.md": spec("superseded in part by specs/x"),
            "specs/open/spec.md": spec("implemented"), "specs/open/tasks.md": tasks(),
        })
        self.commit()
        out = self.run_script("--apply")
        self.assertAt("specs/in-progress/fence", "specs/quoted", "specs/backlog/unowned", "specs/part",
                      "specs/archive/open")
        self.assertIn("implemented, but 1 of its tasks not ticked", out)

    def test_a_placed_feature_with_an_unknown_status_stays(self):
        self.put({"specs/a/spec.md": spec("listo")})
        self.commit()
        self.run_script("--apply", "--place", "a=in-progress")
        out = self.run_script("--apply")
        self.assertIn("Status the script cannot read", out)
        self.assertNotIn("Left alone", out)
        self.assertIn("1 already in place", out)

    def test_other_repositories_are_not_touched(self):
        self.put({"specs/a/spec.md": spec("draft"), "api/.git/HEAD": "x", "api/README.md": "specs/a\n",
                  "api/specs/b/spec.md": spec("draft")})
        self.run_script("--apply")
        self.assertAt("specs/backlog/a", "api/specs/b")
        self.assertEqual(self.text("api/README.md"), "specs/a\n")

    def test_usage_errors(self):
        self.put({"specs/a/spec.md": spec("draft")})
        self.run_script("--only", "nope", code=2)
        self.run_script("--place", "a=done", code=2)
        self.put({"specs/b/spec.md": spec("draft")})
        self.run_script("--only", "a", "--place", "b=archive", code=2)


if __name__ == "__main__":
    unittest.main()
