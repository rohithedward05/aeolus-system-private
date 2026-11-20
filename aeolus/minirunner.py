"""Stdlib-only test runner used inside the sandbox when pytest is unavailable.
Runs as a script (no aeolus imports). Supports plain test_* functions and unittest.TestCase.
Usage: python minirunner.py <test_dir> <out.json> <label>"""
import importlib.util
import json
import sys
import traceback
import unittest
from pathlib import Path


def main(test_dir, out, label):
    results = {}
    root = Path(test_dir)
    files = sorted(root.rglob("test_*.py")) if root.exists() else []
    for f in files:
        mod_id = f"{label}.{f.stem}"
        try:
            spec = importlib.util.spec_from_file_location(f"_t_{label}_{f.stem}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except BaseException:
            results[f"{mod_id}::<import>"] = {"outcome": "error", "message": traceback.format_exc()[-1500:]}
            continue
        for name in sorted(dir(mod)):
            obj = getattr(mod, name)
            if name.startswith("test_") and callable(obj) and not isinstance(obj, type):
                try:
                    obj()
                    results[f"{mod_id}::{name}"] = {"outcome": "pass", "message": ""}
                except AssertionError:
                    results[f"{mod_id}::{name}"] = {"outcome": "fail", "message": traceback.format_exc()[-1500:]}
                except BaseException:
                    results[f"{mod_id}::{name}"] = {"outcome": "error", "message": traceback.format_exc()[-1500:]}
            elif isinstance(obj, type) and issubclass(obj, unittest.TestCase):
                for case in unittest.defaultTestLoader.loadTestsFromTestCase(obj):
                    res = unittest.TestResult()
                    case.run(res)
                    key = f"{mod_id}::{obj.__name__}.{case._testMethodName}"
                    bad = res.failures + res.errors
                    results[key] = ({"outcome": "fail" if res.failures else "error", "message": bad[0][1][-1500:]}
                                    if bad else {"outcome": "pass", "message": ""})
    Path(out).write_text(json.dumps(results), encoding="utf-8")
    sys.exit(0 if all(r["outcome"] == "pass" for r in results.values()) and results else 1)


if __name__ == "__main__":
    main(*sys.argv[1:4])
