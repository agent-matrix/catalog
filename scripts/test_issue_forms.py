"""Check .github/ISSUE_TEMPLATE against GitHub's issue-form rules.

GitHub does not render an invalid form: the "Add a server" link then opens
an empty page. That happened once ("None" is a reserved dropdown option),
so these rules from GitHub's form-schema docs are checked on every change:
https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/syntax-for-githubs-form-schema
https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/common-validation-errors-when-creating-issue-forms
"""
import re
import unittest
from pathlib import Path

import yaml

FORMS = Path(__file__).resolve().parents[1] / ".github" / "ISSUE_TEMPLATE"
TYPES = {"markdown", "textarea", "input", "dropdown", "checkboxes", "upload"}
ATTRS = {
    "markdown": {"value"},
    "textarea": {"label", "description", "placeholder", "value", "render"},
    "input": {"label", "description", "placeholder", "value"},
    "dropdown": {"label", "description", "multiple", "options", "default"},
    "checkboxes": {"label", "description", "options"},
    "upload": {"label", "description"},
}


class IssueForms(unittest.TestCase):
    def forms(self):
        files = sorted(p for p in FORMS.glob("*.yml") if p.name != "config.yml")
        self.assertTrue(files)
        return [(p.name, yaml.safe_load(p.read_text(encoding="utf-8"))) for p in files]

    def test_top_level(self):
        for name, f in self.forms():
            with self.subTest(form=name):
                self.assertIsInstance(f.get("name"), str)
                self.assertTrue(f["name"].strip())
                self.assertIsInstance(f.get("description"), str)
                self.assertTrue(f["description"].strip())
                self.assertIsInstance(f.get("body"), list)
                self.assertTrue(any(b.get("type") != "markdown" for b in f["body"]),
                                "body must contain a non-markdown field")
                if "title" in f:
                    self.assertIsInstance(f["title"], str)
                if "labels" in f:
                    self.assertTrue(isinstance(f["labels"], (list, str)))

    def test_elements(self):
        for name, f in self.forms():
            ids = []
            for i, el in enumerate(f["body"]):
                with self.subTest(form=name, element=i):
                    t = el.get("type")
                    self.assertIn(t, TYPES)
                    attrs = el.get("attributes") or {}
                    self.assertLessEqual(set(attrs), ATTRS[t], f"unknown attributes for {t}")
                    if t == "markdown":
                        self.assertTrue(str(attrs.get("value", "")).strip())
                        continue
                    self.assertTrue(str(attrs.get("label", "")).strip(), "label is required")
                    if "id" in el:
                        self.assertRegex(el["id"], r"^[A-Za-z0-9_-]+$")
                        ids.append(el["id"])
                    v = el.get("validations") or {}
                    self.assertLessEqual(set(v), {"required"})
                    if t == "dropdown":
                        opts = attrs.get("options")
                        self.assertIsInstance(opts, list)
                        self.assertTrue(opts)
                        self.assertTrue(all(isinstance(o, str) and o.strip() for o in opts))
                        self.assertEqual(len(opts), len(set(opts)), "options must be unique")
                        self.assertNotIn("none", [o.strip().lower() for o in opts], '"None" is reserved')
                        if "default" in attrs:
                            self.assertIsInstance(attrs["default"], int)
                            self.assertTrue(0 <= attrs["default"] < len(opts))
                            self.assertNotIn("n/a", [o.strip().lower() for o in opts])
            self.assertEqual(len(ids), len(set(ids)), f"{name}: ids must be unique")

    def test_config(self):
        cfg = yaml.safe_load((FORMS / "config.yml").read_text(encoding="utf-8"))
        self.assertIsInstance(cfg.get("blank_issues_enabled"), bool)
        for link in cfg.get("contact_links") or []:
            self.assertEqual(set(link), {"name", "url", "about"})
            self.assertTrue(re.match(r"^https://", link["url"]))


if __name__ == "__main__":
    unittest.main()
