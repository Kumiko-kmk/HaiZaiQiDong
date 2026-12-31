from __future__ import annotations

import json
import os
import subprocess
from unittest.mock import patch

from gui.state import AppState
from presets.registry import MAX_JSON_BYTES, MAX_PREVIEW_BYTES, PNG_SIGNATURE
from tests.support import RegistryTestCase, make_app_service, write_preset


class PresetImportTests(RegistryTestCase):
    split_registry = True

    def test_export_roundtrip_preserves_metadata_and_does_not_write_in_library(self):
        path = write_preset(self.root, "piece", tags=["画布"], menu_order=18)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["notes"] = "保留附加信息"
        path.write_text(json.dumps(data))
        original = self.registry.import_json(path)
        for target in (self.custom_dir / "piece.json", self.builtin_dir / "other.json", self.root / "bad.svg"):
            with self.assertRaises(ValueError):
                self.registry.export_json(original.id, target)
        copy = self.root / "backup.json"
        self.registry.export_json(original.id, copy)
        self.assertEqual(json.loads(copy.read_text(encoding="utf-8"))["notes"], "保留附加信息")
        self.registry.delete_custom_preset(original.id)
        self.assertEqual(self.registry.import_json(copy), original)

    def test_external_edit_cannot_be_overwritten_or_deleted_from_an_old_session(self):
        path = write_preset(self.custom_dir, "draft")
        self.registry.reload()
        external = '{"id":"draft","name":"new","strokes":[{"points":[[1,2]]}]}'
        path.write_text(external)
        with self.assertRaisesRegex(ValueError, "外部更改"):
            self.registry.rename_custom_preset("draft", "old")
        with self.assertRaisesRegex(ValueError, "外部更改"):
            self.registry.delete_custom_preset("draft")
        self.assertEqual(path.read_text(), external)

    def test_imported_preset_is_selectable_editable_and_survives_restart(self):
        write_preset(self.builtin_dir, "default")
        self.registry.reload()
        service = make_app_service(registry=self.registry, state=AppState.IDLE).service
        service.refresh_presets()
        path = write_preset(self.root, "小猫-2")
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        state = service.import_json(path)
        self.assertEqual(state["selectedPresetId"], "小猫-2")
        self.assertEqual(state["importedPresetId"], "小猫-2")
        self.assertEqual(state["libraryCount"], 2)
        self.registry.reload()
        self.assertEqual(self.registry.get_editable_custom_preset("小猫-2").name, "小猫-2")
        self.assertEqual(service.load_custom_preset_for_edit("小猫-2")["status"], "loaded")

    def test_changing_only_an_extra_field_invalidates_the_loaded_snapshot(self):
        path = write_preset(self.custom_dir, "draft")
        self.registry.reload()
        self.registry.rename_custom_preset("draft", "新名称")
        data = json.loads(path.read_text(encoding="utf-8"))
        data["notes"] = "外部新增的备注"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "外部更改"):
            self.registry.delete_custom_preset("draft")
        self.assertEqual(json.loads(path.read_text()), data)

    def test_reusing_an_id_never_reuses_or_deletes_a_different_drawing_preview(self):
        original = self.registry.create_canvas_preset(
            name="旧图", strokes=[[[0, 0], [1, 1]]],
            canvas_width=400, canvas_height=200, preview_png=PNG_SIGNATURE + b"old",
        )
        thumbnail = self.registry.preview_path(original.id)
        legacy = thumbnail.with_name(f"{original.id}.png")
        legacy.write_bytes(PNG_SIGNATURE + b"legacy")
        # Simulate a manual move or a previous uninstall that left thumbnails.
        (self.custom_dir / f"{original.id}.json").rename(self.root / "original.json")
        self.registry.reload()
        service = make_app_service(registry=self.registry, state=AppState.IDLE).service
        imported = service.import_json(write_preset(self.root, original.id))
        for state in (imported, service.refresh_presets()):
            [card] = state["presets"]
            self.assertEqual(card["previewUrl"], "")
            self.assertTrue(card["strokes"])
        self.registry.delete_custom_preset(original.id)
        self.assertEqual(thumbnail.read_bytes(), PNG_SIGNATURE + b"old")
        self.assertEqual(legacy.read_bytes(), PNG_SIGNATURE + b"legacy")

    def test_preview_follows_geometry_across_rename_restart_and_external_edits(self):
        original = self.registry.create_canvas_preset(
            name="图", strokes=[[[0, 0], [1, 1]]],
            canvas_width=400, canvas_height=200, preview_png=PNG_SIGNATURE + b"original",
        )
        thumbnail = self.registry.preview_path(original.id)
        self.registry.rename_custom_preset(original.id, "新名字")
        self.registry.reload()
        self.assertEqual(self.registry.preview_path(original.id), thumbnail)
        path = self.custom_dir / f"{original.id}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["strokes"] = [{"points": [[1, 2], [3, 4]]}]
        path.write_text(json.dumps(data))
        self.registry.reload()
        self.assertIsNone(self.registry.preview_path(original.id))
        self.assertEqual(thumbnail.read_bytes(), PNG_SIGNATURE + b"original")

    def test_preview_directory_redirect_cannot_read_write_or_delete_external_files(self):
        path = write_preset(self.custom_dir, "draft")
        self.registry.reload()
        outside = self.root / "outside"
        outside.mkdir()
        original = outside / "draft.png"
        original.write_bytes(b"other program")
        link = self.registry.preview_dir
        if os.name == "nt":
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                           capture_output=True, check=True)
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(outside, target_is_directory=True)
        self.assertIsNone(self.registry.preview_path("draft"))
        with self.assertRaisesRegex(ValueError, "预览图路径"):
            self.registry.update_canvas_preset(
                "draft", name="画", preview_png=PNG_SIGNATURE, strokes=[[[0, 0], [1, 1]]],
                canvas_width=400, canvas_height=200,
            )
        self.assertEqual(original.read_bytes(), b"other program")
        self.registry.delete_custom_preset("draft")
        self.assertFalse(path.exists())
        self.assertEqual(original.read_bytes(), b"other program")

    def test_oversized_old_thumbnail_prevents_update_without_replacing_either_file(self):
        options = dict(strokes=[[[0, 0], [1, 1]]], canvas_width=400, canvas_height=200)
        preset = self.registry.create_canvas_preset(name="原稿", preview_png=PNG_SIGNATURE, **options)
        thumbnail = self.registry.preview_path(preset.id)
        thumbnail.write_bytes(b"x" * (MAX_PREVIEW_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "已有预览图"):
            self.registry.update_canvas_preset(
                preset.id, name="修改", preview_png=PNG_SIGNATURE, **options,
            )
        with self.assertRaisesRegex(ValueError, "已有预览图"):
            self.registry.update_canvas_preset(
                preset.id, name="换图", preview_png=PNG_SIGNATURE, strokes=[[[0, 0], [0, 1]]],
                canvas_width=400, canvas_height=200,
            )
        self.assertEqual(self.registry.get_editable_custom_preset(preset.id).name, "原稿")
        self.assertEqual(thumbnail.stat().st_size, MAX_PREVIEW_BYTES + 1)

    def test_import_during_preview_does_not_change_library(self):
        service = make_app_service(registry=self.registry, state=AppState.READY).service
        service.import_json(write_preset(self.root, "another"))
        self.assertFalse(self.registry.list_presets())

    def test_invalid_identifiers_never_become_filenames(self):
        path = write_preset(self.root, "candidate")
        data = json.loads(path.read_text())
        for name in ("../sibling", r"..\sibling", "C:example", "NUL", "Lpt1.backup",
                     ".hidden", "a|b", "a.", "x\0y", "", None):
            with self.subTest(name=name):
                path.write_text(json.dumps(dict(data, id=name)))
                with self.assertRaises(ValueError):
                    self.registry.import_json(path)
                self.assertIsNone(self.registry.preview_path(name))
        self.assertFalse((self.root / "sibling.json").exists())
        self.assertFalse(list(self.custom_dir.glob("*.json")))

    def test_duplicate_import_cannot_override_any_preset(self):
        builtin = write_preset(self.builtin_dir, "BuiltIn", tags=["自定义"])
        self.registry.reload()
        original = builtin.read_bytes()
        for identifier in ["BuiltIn", "builtin"]:
            with self.assertRaisesRegex(ValueError, "已存在"):
                self.registry.import_json(write_preset(self.root, identifier))
        self.assertEqual(builtin.read_bytes(), original)
        with self.assertRaises(ValueError):
            self.registry.delete_custom_preset("BuiltIn")
        path = write_preset(self.root, "local")
        self.registry.import_json(path)
        stored = self.custom_dir / path.name
        previous = stored.read_bytes()
        path.write_text(path.read_text().replace('"name": "local"', '"name": "new"'))
        with self.assertRaisesRegex(ValueError, "已存在"):
            self.registry.import_json(path)
        self.assertEqual(stored.read_bytes(), previous)

    def test_bad_files_and_duplicate_ids_are_skipped_without_hiding_builtins(self):
        good = write_preset(self.builtin_dir, "keep")
        write_preset(self.custom_dir, "keep", tags=["自定义"])
        bad = (None, {}, {"segments": [None]}, {"segments": [{"type": "line"}]},
               {"segments": [{"type": "line", "to": [1, 2]}]},
               {"points": [[1, None]]}, {"points": [[1, "nan"]]},
               {"points": [[0, 0], [1e15, 1]]})
        for index, stroke in enumerate(bad):
            (self.custom_dir / f"bad-{index}.json").write_text(
                json.dumps({"id": f"bad-{index}", "strokes": [stroke]})
            )
        with self.assertLogs("presets.registry", level="WARNING"):
            self.registry.reload()
        self.assertEqual([p.id for p in self.registry.list_presets()], ["keep"])
        self.assertEqual(self.registry.list_presets()[0].tags, ())
        self.assertTrue(good.is_file())

    def test_files_larger_than_the_import_limit_are_rejected(self):
        path = self.root / "large.json"
        path.write_bytes(b" " * (MAX_JSON_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "过大"):
            self.registry.import_json(path)

    def test_refresh_replaces_stale_selection_and_clears_an_empty_library(self):
        path = write_preset(self.custom_dir, "fav")
        service = make_app_service(registry=self.registry, state=AppState.IDLE).service
        service.refresh_presets()
        path.write_text(path.read_text().replace('"name": "fav"', '"name": "new"'))
        service.refresh_presets()
        self.assertEqual(service.selected_preset.name, "new")
        path.unlink()
        self.assertIsNone(service.refresh_presets()["selectedPresetId"])
        self.assertEqual(service.confirm_card()["appState"], "idle")

    def test_move_inside_stroke_lifts_the_pen(self):
        path = self.root / "two.json"
        path.write_text(json.dumps({"id": "two", "strokes": [{"segments": [
            {"type": "move", "to": [0, 0]}, {"type": "line", "to": [1, 2]},
            {"type": "move", "to": [3, 4]}, {"type": "line", "to": [5, 6]},
        ]}]}))
        preset = self.registry.import_json(path)
        self.assertEqual([s.points for s in preset.strokes], [[(0, 0), (1, 2)], [(3, 4), (5, 6)]])

    def test_failed_update_preserves_original_json_and_thumbnail(self):
        options = dict(strokes=[[[0, 0], [1, 1]]], canvas_width=400, canvas_height=200)
        preset = self.registry.create_canvas_preset(name="原稿", preview_png=PNG_SIGNATURE, **options)
        saved = self.custom_dir / f"{preset.id}.json"
        original_bytes = saved.read_bytes()
        original_replace = type(saved).replace

        def fail_json_replace(path, target):
            if target == saved:
                raise OSError("write failed")
            return original_replace(path, target)

        with patch.object(type(saved), "replace", fail_json_replace), self.assertRaises(OSError):
            self.registry.update_canvas_preset(
                preset.id, name="修改", preview_png=PNG_SIGNATURE + b"new", **options
            )
        self.assertEqual(saved.read_bytes(), original_bytes)
        self.assertEqual(self.registry.preview_path(preset.id).read_bytes(), PNG_SIGNATURE)
        self.assertEqual(self.registry.list_presets()[0].name, "原稿")
        self.assertFalse(list(self.custom_dir.rglob("*.tmp")))
