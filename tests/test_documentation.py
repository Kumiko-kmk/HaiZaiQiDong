"""Check user-facing examples against the running importers."""

import json
import re
from pathlib import Path

from presets.svg_import import svg_to_stroke_dicts
from tests.support import PROJECT_ROOT, RegistryTestCase


class DocumentationTests(RegistryTestCase):
    def test_relative_links_and_screenshots_exist(self):
        for relative in ("README.md", "tests/README.md", "docs/PRESETS.md"):
            document = PROJECT_ROOT / relative
            text = document.read_text(encoding="utf-8")
            for link in re.findall(r"\]\(([^)\s]+)\)", text):
                if "://" in link or link.startswith("#"):
                    continue
                file = document.parent / link.partition("#")[0]
                with self.subTest(document=relative, link=link):
                    self.assertTrue(file.is_file(), f"Missing {file}")

    def test_all_documented_json_examples_are_importable(self):
        docs = PROJECT_ROOT / "docs"
        guide = (docs / "PRESETS.md").read_text(encoding="utf-8")
        examples = list((docs / "examples").glob("*.json"))
        self.assertTrue(examples)
        for index, source in enumerate(re.findall(r"```json\n(.*?)\n```", guide, re.S)):
            file = Path(self.root, "examples", f"guide-{index}.json")
            file.parent.mkdir(exist_ok=True)
            file.write_text(source, encoding="utf-8")
            examples.append(file)
        for path in examples:
            with self.subTest(example=path.name):
                preset = self.registry.import_json(path)
                self.assertEqual(preset.name, json.loads(path.read_text(encoding="utf-8"))["name"])
                self.assertTrue(preset.strokes)
        self.registry.reload()
        self.assertEqual(len(self.registry.list_presets()), len(examples))

    def test_svg_example_can_be_loaded(self):
        source = PROJECT_ROOT / "presets" / "data" / "lineart_star_scene.svg"
        self.assertTrue(svg_to_stroke_dicts(source.read_text(encoding="utf-8")))
