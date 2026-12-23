#!/usr/bin/env python3
"""Regression tests for Prompt 9: no duplicate dictionary keys in Theme Hub i18n."""

from __future__ import annotations

import ast
from pathlib import Path
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
TH = REPO_ROOT / "config" / "theme-hub"


class I18nKeysTests(unittest.TestCase):
    def test_no_duplicate_dict_keys_in_i18n(self):
        path = TH / "i18n.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        dups: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                seen: dict[str, int] = {}
                for k in node.keys:
                    if isinstance(k, ast.Constant) and isinstance(k.value, str):
                        if k.value in seen:
                            dups.append(f"{k.value!r} (lines {seen[k.value]} and {k.lineno})")
                        else:
                            seen[k.value] = k.lineno
        self.assertEqual(dups, [], f"Duplicate keys in i18n.py:\n" + "\n".join(dups))

    def test_collect_and_build_buttons_split(self):
        i18n_src = (TH / "i18n.py").read_text(encoding="utf-8")
        extra_src = (TH / "extra_pages.py").read_text(encoding="utf-8")
        self.assertIn('"Собрать пакет": "Build Repo"', i18n_src)
        self.assertIn('"Собрать отчёт": "Collect Report"', i18n_src)
        self.assertNotIn('"Собрать":', i18n_src)
        self.assertIn('label="Собрать отчёт"', extra_src)
        self.assertIn('label="Собрать пакет"', extra_src)


if __name__ == "__main__":
    unittest.main()
