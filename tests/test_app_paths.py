from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from core import app_paths


class FrozenPresetSyncTests(TestCase):
    def test_empty_bundle_never_retires_existing_presets(self):
        with TemporaryDirectory() as directory:
            bundle = Path(directory) / "empty"
            bundle.mkdir()
            data = Path(directory) / "data"
            data.mkdir()
            path = data / "sts2_current.json"
            path.write_bytes(b"existing preset")
            with patch.object(app_paths, "bundled_presets_dir", return_value=bundle):
                app_paths._sync_bundled_presets(data)
            self.assertEqual(path.read_bytes(), b"existing preset")

    def test_sync_error_reads_bundled_presets_without_replacing_old_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "bundle"
            with (
                patch.object(app_paths, "is_frozen", return_value=True),
                patch.object(app_paths, "user_data_root", return_value=root / "user"),
                patch.object(app_paths, "bundled_presets_dir", return_value=bundle),
                patch.object(app_paths, "_sync_bundled_presets", side_effect=OSError("read only")),
                self.assertLogs("core.app_paths", level="WARNING"),
            ):
                self.assertEqual(app_paths.presets_data_dir(), bundle)

    def test_existing_builtin_mirror_is_upgraded_and_retired_files_removed(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "bundle"
            user = root / "user"
            bundled_data = bundle / "presets" / "data"
            user_data = user / "presets" / "data"
            bundled_data.mkdir(parents=True)
            user_data.mkdir(parents=True)

            current = bundled_data / "sts2_honed_blade.json"
            current.write_text('{"revision": 2}', encoding="utf-8")
            (user_data / current.name).write_text('{"revision": 1}', encoding="utf-8")
            retired = user_data / "sts2_difficulties.json"
            retired.write_text("{}", encoding="utf-8")
            unrelated = user_data / "sts2_honed_blade.json.tmp"
            unrelated.write_bytes(b"untouched")
            legacy_custom = user_data / "my_legacy_preset.json"
            legacy_custom.write_text("{}", encoding="utf-8")

            with (
                patch.object(app_paths, "is_frozen", return_value=True),
                patch.object(app_paths, "bundle_root", return_value=bundle),
                patch.object(app_paths, "user_data_root", return_value=user),
            ):
                result = app_paths.presets_data_dir()

            self.assertEqual(result, user_data)
            self.assertEqual(
                (user_data / current.name).read_text(encoding="utf-8"),
                '{"revision": 2}',
            )
            self.assertFalse(retired.exists())
            self.assertTrue(legacy_custom.exists())
            self.assertEqual(unrelated.read_bytes(), b"untouched")
            backups = (user / "presets" / "backups").glob("*.json")
            self.assertCountEqual([p.read_bytes() for p in backups], [b'{"revision": 1}', b'{}'])

    def test_backup_failure_preserves_previous_file(self):
        with TemporaryDirectory() as directory:
            bundle = Path(directory) / "bundle"
            user_data = Path(directory) / "data"
            bundle.mkdir()
            user_data.mkdir()
            path = user_data / "sts2_custom.json"
            path.write_bytes(b"legacy")
            (bundle / path.name).write_bytes(b"replacement")
            with (
                patch.object(app_paths, "bundled_presets_dir", return_value=bundle),
                patch.object(app_paths.shutil, "copyfileobj", side_effect=OSError("disk full")),
                self.assertRaises(OSError),
            ):
                app_paths._sync_bundled_presets(user_data)
            self.assertEqual(path.read_bytes(), b"legacy")
            self.assertFalse(list((Path(directory) / "backups").glob("*.json")))

    def test_retries_do_not_back_up_the_same_readonly_file_repeatedly(self):
        with TemporaryDirectory() as directory:
            bundle = Path(directory) / "bundle"
            data = Path(directory) / "data"
            bundle.mkdir()
            data.mkdir()
            path = data / "sts2_draft.json"
            path.write_bytes(b"old")
            (bundle / path.name).write_bytes(b"update")
            with (
                patch.object(app_paths, "bundled_presets_dir", return_value=bundle),
                patch.object(Path, "replace", side_effect=PermissionError("locked")),
            ):
                for _ in range(5):
                    with self.assertRaises(PermissionError):
                        app_paths._sync_bundled_presets(data)
                self.assertEqual(path.read_bytes(), b"old")
                path.write_bytes(b"edited")
                with self.assertRaises(PermissionError):
                    app_paths._sync_bundled_presets(data)
            backups = (Path(directory) / "backups").glob("*.json")
            self.assertCountEqual([p.read_bytes() for p in backups], [b"old", b"edited"])

    def test_unchanged_builtin_is_left_untouched(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "bundle"
            user = root / "user"
            bundled_data = bundle / "presets" / "data"
            user_data = user / "presets" / "data"
            bundled_data.mkdir(parents=True)
            user_data.mkdir(parents=True)

            source = bundled_data / "sts2_current.json"
            target = user_data / source.name
            source.write_text('{"revision": 2}', encoding="utf-8")
            target.write_text('{"revision": 2}', encoding="utf-8")
            original_mtime = target.stat().st_mtime_ns

            with (
                patch.object(app_paths, "is_frozen", return_value=True),
                patch.object(app_paths, "bundle_root", return_value=bundle),
                patch.object(app_paths, "user_data_root", return_value=user),
            ):
                app_paths.presets_data_dir()

            self.assertEqual(target.stat().st_mtime_ns, original_mtime)


class UserDataPathTests(TestCase):
    def test_legacy_user_data_is_copied_to_project_named_directory(self) -> None:
        with TemporaryDirectory() as directory:
            appdata = Path(directory)
            legacy = appdata / app_paths.LEGACY_APP_NAME
            legacy.mkdir()
            (legacy / "presets.json").write_text("legacy", encoding="utf-8")

            with patch.dict(app_paths.os.environ, {"APPDATA": str(appdata)}):
                result = app_paths.user_data_root()

            self.assertEqual(result, appdata / "HaiZaiQiDong")
            self.assertEqual(
                (result / "presets.json").read_text(encoding="utf-8"),
                "legacy",
            )
            self.assertTrue((legacy / "presets.json").is_file())
