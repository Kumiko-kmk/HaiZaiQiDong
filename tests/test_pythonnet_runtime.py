"""The packaged app should use the same default CLR domain as source runs."""

import unittest
import xml.etree.ElementTree as ElementTree

from tests.support import PROJECT_ROOT


class PythonnetRuntimeTests(unittest.TestCase):
    def test_default_appdomain_configuration_is_beside_the_executable(self):
        spec = (PROJECT_ROOT / "HaiZaiQiDong.spec").read_text(encoding="utf-8")
        self.assertIn('project_dir / "pythonnet.runtime.config"', spec)
        self.assertIn('Path(DISTPATH) / "HaiZaiQiDong" / "HaiZaiQiDong.exe.config"', spec)
        main = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
        self.assertNotIn("set_runtime(", main)

    def test_config_for_the_bundled_dotnet_runtime(self):
        config = PROJECT_ROOT / "pythonnet.runtime.config"
        runtime = ElementTree.parse(config).getroot().find("runtime")
        self.assertIsNotNone(runtime)
        setting = runtime.find("loadFromRemoteSources")
        self.assertIsNotNone(setting)
        self.assertEqual(setting.attrib.get("enabled"), "true")
