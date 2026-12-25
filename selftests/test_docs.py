"""The documentation says what the code does: links, commands, options and settings."""

import argparse
import importlib.machinery
import importlib.util
import re
import sys
import tomllib
import unittest
from dataclasses import MISSING, fields
from pathlib import Path

from devkit.core import config

ROOT = Path(__file__).resolve().parent.parent
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
SECTIONS = {"build": config.Build, "routers": config.Router, "profiles": config.Profile, "tools": config.Tool}

FENCE = re.compile(r"^```(\w*)\n(.*?)^```$", re.M | re.S)
SPAN = re.compile(r"`([^`\n]+)`")
LINK = re.compile(r"\]\(([^)\s]+)\)")
HEADING = re.compile(r"^#+ (.+)$", re.M)
OPTION = re.compile(r"(?<!\S)--?[a-z][a-z-]*")
SECTION = re.compile(r"^## `\[(\w+)[^\]]*\]`.*?\n(.*?)(?=^## |\Z)", re.M | re.S)
ROW = re.compile(r"^\| `(\w+)` \| (.*?) \|", re.M)


def load_parser():
    """./dev has no .py extension, so a plain import cannot find it."""
    loader = importlib.machinery.SourceFileLoader("dev_command", str(ROOT / "dev"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("dev_command", loader))
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module.parser()


def options_by_command():
    commands = next(a for a in load_parser()._actions if isinstance(a, argparse._SubParsersAction)).choices
    return {name: set(sub._option_string_actions) for name, sub in commands.items()}


def anchor(heading):
    return re.sub(r"[^\w\- ]", "", heading.lower()).strip().replace(" ", "-")


def code(text):
    """Every line of a code block and every `span`."""
    for _, block in FENCE.findall(text):
        yield from block.splitlines()
    yield from SPAN.findall(FENCE.sub("", text))


class Docs(unittest.TestCase):
    def test_every_relative_link_resolves(self):
        for page in PAGES:
            text = page.read_text()
            for link in LINK.findall(FENCE.sub("", text)):
                if re.match(r"\w+:", link):
                    continue
                path, _, part = link.partition("#")
                target = (page.parent / path).resolve() if path else page
                self.assertTrue(target.exists(), f"{page.name}: {link} leads nowhere")
                if part:
                    self.assertIn(part, map(anchor, HEADING.findall(FENCE.sub("", target.read_text()))), link)

    def test_every_page_is_linked_from_the_readme(self):
        linked = LINK.findall((ROOT / "README.md").read_text())
        for page in PAGES[1:]:
            self.assertIn(f"docs/{page.name}", linked)

    def test_every_command_and_option_exists(self):
        known = options_by_command()
        anywhere = set().union(*known.values())
        for page in PAGES:
            text = page.read_text()
            for line in code(text):
                for name, rest in re.findall(r"\./dev +([a-z][\w-]*)([^#|;&]*)", line):
                    self.assertIn(name, known, line)
                    for option in OPTION.findall(rest):
                        self.assertIn(option, known[name], line)
                if line.startswith("--"):
                    self.assertIn(OPTION.match(line).group(), anywhere, line)

    def test_every_command_is_in_the_readme(self):
        mentioned = set(re.findall(r"\./dev ([a-z]+)", (ROOT / "README.md").read_text()))
        self.assertEqual(mentioned, set(options_by_command()))

    def test_settings_page_matches_the_config(self):
        described = {name: dict(ROW.findall(body)) for name, body in SECTION.findall((ROOT / "docs/settings.md").read_text())}
        self.assertEqual(set(described), set(SECTIONS))
        for section, kind in SECTIONS.items():
            expected = {}
            for f in fields(kind):
                if f.name != "name":
                    expected[f.name] = "required" if f.default is MISSING else f"`{f.default}`" if f.default not in ("", ()) else "empty"
            self.assertEqual(described[section], expected, section)

    def test_every_toml_block_parses_and_uses_known_settings(self):
        for page in PAGES:
            text = page.read_text()
            for language, block in FENCE.findall(text):
                if language != "toml":
                    continue
                for section, table in tomllib.loads(block).items():
                    if not isinstance(table, dict):
                        continue        # a setting of openwrt-router-test, which has no sections
                    self.assertIn(section, SECTIONS)
                    known = {f.name for f in fields(SECTIONS[section])} - {"name"}
                    for values in [table] if section == "build" else table.values():
                        self.assertLessEqual(set(values), known, section)


if __name__ == "__main__":
    unittest.main()
