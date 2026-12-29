import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from depbisect.core import Change, Outcome, apply, diff, isolate, read_pins

class Core(unittest.TestCase):
    def test_diff_add_remove_update(self):
        good = {"a":"1","b":"1"}
        bad = {"b":"2","c":"1"}
        changes = diff(good,bad)
        self.assertEqual(apply(good,changes),bad)
        self.assertEqual([c.name for c in changes],["a","b","c"])
        self.assertEqual(good,{"a":"1","b":"1"})
    def test_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"pins"
            p.write_text("# comment\nFoo_bar==1.2\n")
            self.assertEqual(read_pins(p),{"foo-bar":"1.2"})
            p.write_text("foo==1\nFoo==2")
            with self.assertRaises(ValueError): read_pins(p)
            for invalid in ("foo>=1", "foo==1;sys_platform=='linux'", "-r other.txt", "foo @ file:///tmp/a"):
                p.write_text(invalid)
                with self.assertRaises(ValueError): read_pins(p)
    def test_pins_utf8_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "pins"
            for prefix in ("", "# comment\n"):
                with self.subTest(prefix=prefix):
                    snapshot = prefix + "Foo_bar==1.2 # pinned\nbaz==3\n"
                    p.write_text(snapshot, encoding="utf-8")
                    expected = read_pins(p)
                    self.assertEqual(expected, {"foo-bar": "1.2", "baz": "3"})
                    p.write_text(snapshot, encoding="utf-8-sig")
                    self.assertEqual(read_pins(p), expected)

    def test_pins_utf8_bom_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "pins"
            p.write_text("Foo_bar==1\nfoo.bar==2\n", encoding="utf-8-sig")
            with self.assertRaisesRegex(ValueError, ":2: duplicate package foo-bar"):
                read_pins(p)
            p.write_text("foo==1\nbar>=2\n", encoding="utf-8-sig")
            with self.assertRaisesRegex(ValueError, ":2: expected an exact name==version pin"):
                read_pins(p)

    def test_pep440_versions_are_kept_as_written(self):
        versions = ("2026.12", "1!2.0", "1.0a1", "1.0rc1", "1.0.post2", "1.0-1", "1.0.dev3",
                    "1!1.0rc1.post2.dev3+cu121", "1.0+ubuntu.1", "1.0-Alpha.1", "v1.0")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "pins"
            p.write_text("".join(f"pkg{i}=={version}\n" for i, version in enumerate(versions)))
            self.assertEqual(read_pins(p), {f"pkg{i}": version for i, version in enumerate(versions)})

    def test_malformed_versions_report_file_and_line(self):
        versions = ("1!!2", "1!", "1..2", "1.", "latest", "1.0-x", "1.0+", "1.0+a..b",
                    "1.0rc1rc2", "1.0.dev1.post1", "2004d")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "pins"
            for version in versions:
                with self.subTest(version=version):
                    p.write_text(f"# comment\ngood==1.0\nFoo_bar=={version}  # pinned\n")
                    with self.assertRaises(ValueError) as caught:
                        read_pins(p)
                    self.assertEqual(str(caught.exception),
                                     f"{p}:3: foo-bar is not pinned to a valid PEP 440 version")

    def setUp(self):
        self.changes = tuple(Change(str(i),"1","2") for i in range(8))
    def test_interaction(self):
        def probe(changes):
            return (Outcome.FAIL if {"2","6"} <= {c.name for c in changes} else Outcome.PASS, "test")
        r = isolate(self.changes,probe)
        self.assertEqual(r.status,"FOUND")
        self.assertEqual({c.name for c in r.changes},{"2","6"})
        self.assertTrue(r.one_minimal)
    def test_unknown_is_not_pass(self):
        def probe(changes):
            if not changes: return Outcome.PASS,""
            if len(changes)==8: return Outcome.FAIL,""
            return Outcome.UNKNOWN,""
        r = isolate(self.changes,probe)
        self.assertEqual(r.status,"PARTIAL")
        self.assertFalse(r.one_minimal)
    def test_budget(self):
        r = isolate(self.changes,lambda c:(Outcome.FAIL if c else Outcome.PASS,""),budget=2)
        self.assertEqual(r.status,"PARTIAL")
        self.assertEqual(len(r.trials),2)
    def test_invalid_api_budgets_rejected_before_probing(self):
        def probe(changes):
            self.fail("invalid budget must not execute any probes")

        for budget in (float("nan"), float("inf"), float("-inf"), 2.5, 2.0,
                       True, False, 1, 0, -2, "3", None):
            with self.subTest(budget=budget):
                with self.assertRaisesRegex(ValueError, "budget"):
                    isolate(self.changes, probe, budget=budget)

    def test_invalid_changes_rejected_before_probing(self):
        def probe(changes):
            self.fail("invalid changes must not execute any probes")

        invalid = (
            ((Change("a", "1", "2"), Change("a", "2", "3")), "duplicate"),
            ((Change("a", "1", "2"), Change("b", "1", "2"), Change("a", None, "1")), "duplicate"),
            ((Change("a", "1", "1"),), "no difference"),
            ((Change("a", None, None),), "no difference"),
            ((Change("Bad_Name", "1", "2"),), "invalid package name"),
            ((Change("a b", "1", "2"),), "invalid package name"),
            ((Change("a/b", "1", "2"),), "invalid package name"),
            ((Change("", "1", "2"),), "invalid package name"),
            ((Change(None, "1", "2"),), "invalid package name"),
        )
        for changes, message in invalid:
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, message):
                    isolate(changes, probe)

    def test_diff_generated_changes_are_accepted(self):
        good = {"a": "1", "b": "1", "c": "1"}
        bad = {"b": "2", "c": "1", "d": "1"}
        calls = []

        def probe(changes):
            calls.append(changes)
            return (Outcome.FAIL if "b" in {c.name for c in changes} else Outcome.PASS, "test")

        result = isolate(diff(good, bad), probe)
        self.assertEqual(result.status, "FOUND")
        self.assertEqual([c.name for c in result.changes], ["b"])
        self.assertTrue(calls)

    def test_integer_budget_preserves_complete_repeat_groups(self):
        for budget, repeats, expected_calls in ((2, 1, 2), (4, 2, 4), (5, 2, 4)):
            with self.subTest(budget=budget, repeats=repeats):
                calls = []

                def probe(changes):
                    calls.append(changes)
                    return (Outcome.FAIL if changes else Outcome.PASS, "test")

                result = isolate(self.changes, probe, budget=budget, repeats=repeats)
                self.assertEqual(len(calls), expected_calls)
                self.assertEqual(len(result.trials), expected_calls)
                self.assertEqual(result.status, "PARTIAL")

    def test_unknown_probe_is_timed(self):
        with patch("depbisect.core.monotonic", side_effect=[10, 11.25]):
            result = isolate(self.changes, lambda c: (Outcome.UNKNOWN, "test command timed out"))
        self.assertEqual(result.trials[0].duration_seconds, 1.25)
    def test_baseline(self):
        r = isolate(self.changes,lambda c:(Outcome.FAIL,""))
        self.assertEqual(r.status,"BASELINE_NOT_PASSING")
        self.assertEqual(r.boundary_evidence,"OBSERVED_FAIL")
    def test_baseline_zero_probe_budget_lt_repeats(self):
        calls = 0
        def probe(c):
            nonlocal calls
            calls += 1
            return (Outcome.PASS, "ok")
        r = isolate(self.changes, probe, budget=2, repeats=3)
        self.assertEqual(r.status, "BASELINE_NOT_PASSING")
        self.assertEqual(r.boundary_evidence, "NOT_ATTEMPTED")
        self.assertEqual(r.trials, [])
        self.assertEqual(calls, 0)
    def test_baseline_observed_unknown_and_mixed_repeats(self):
        r = isolate(self.changes, lambda c: (Outcome.UNKNOWN, "timeout"))
        self.assertEqual(r.status, "BASELINE_NOT_PASSING")
        self.assertEqual(r.boundary_evidence, "OBSERVED_UNKNOWN")
        outcomes = iter([(Outcome.PASS, "ok"), (Outcome.FAIL, "flaky")])
        r_mixed = isolate(self.changes, lambda c: next(outcomes), budget=4, repeats=2)
        self.assertEqual(r_mixed.status, "BASELINE_NOT_PASSING")
        self.assertEqual(r_mixed.boundary_evidence, "OBSERVED_UNKNOWN")
        self.assertEqual(len(r_mixed.trials), 2)
    def test_not_reproduced(self):
        r = isolate(self.changes,lambda c:(Outcome.PASS,""))
        self.assertEqual(r.status,"REGRESSION_NOT_REPRODUCED")
        self.assertEqual(r.boundary_evidence,"OBSERVED_PASS")
    def test_regression_not_attempted_and_mixed_repeats(self):
        r_skip = isolate(self.changes, lambda c: (Outcome.PASS, "ok"), budget=2, repeats=2)
        self.assertEqual(r_skip.status, "REGRESSION_NOT_REPRODUCED")
        self.assertEqual(r_skip.boundary_evidence, "NOT_ATTEMPTED")
        self.assertEqual(len(r_skip.trials), 2)
        seq = iter([
            (Outcome.PASS, "ok"), (Outcome.PASS, "ok"),
            (Outcome.FAIL, "bad"), (Outcome.PASS, "flaky"),
        ])
        r_mixed = isolate(self.changes, lambda c: next(seq), budget=4, repeats=2)
        self.assertEqual(r_mixed.status, "REGRESSION_NOT_REPRODUCED")
        self.assertEqual(r_mixed.boundary_evidence, "OBSERVED_UNKNOWN")
        self.assertEqual(len(r_mixed.trials), 4)
    def test_empty(self):
        r = isolate((),lambda c:(Outcome.PASS,""))
        self.assertEqual(r.status,"NO_CHANGES")

    def test_distribution_name_boundaries_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"pins"
            p.write_text("a==1\nFoo_bar.baz-2==1.2\na--b==3\n")
            self.assertEqual(read_pins(p), {"a": "1", "foo-bar-baz-2": "1.2", "a-b": "3"})
            for invalid in ("demo-==1", "demo.==1", "demo_==1", "-demo==1", ".demo==1", "_demo==1", "a-.==1"):
                p.write_text(invalid)
                with self.assertRaises(ValueError, msg=invalid):
                    read_pins(p)
            for dup in ("foo_bar==1\nfoo-bar==2", "Foo.Bar==1\nfoo__bar==2"):
                p.write_text(dup)
                with self.assertRaises(ValueError, msg=dup):
                    read_pins(p)

if __name__=="__main__": unittest.main()
