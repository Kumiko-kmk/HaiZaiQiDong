"""Exercise the actual HTML and Python bridge without a live global mouse hook."""

import os
import shutil
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright

from gui.state import AppState
from gui.web_api import WebApi
from presets.registry import PresetRegistry
from tests.support import PROJECT_ROOT, WEB_ROOT, make_app_service


class StaticFiles(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class BrowserCase(unittest.TestCase):
    device_scale_factor = 1.25

    @classmethod
    def setUpClass(cls):
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(StaticFiles, directory=str(WEB_ROOT)))
        cls.addClassCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.shutdown)
        cls.url = f"http://127.0.0.1:{server.server_port}/index.html"
        runtime = sync_playwright().start()
        cls.addClassCleanup(runtime.stop)
        executable = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium")
        cls.browser = runtime.chromium.launch(executable_path=executable)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        screen = patch("core.preset_fit.get_screen_size", return_value=(1920, 1080))
        screen.start()
        self.addCleanup(screen.stop)
        self.registry = PresetRegistry(PROJECT_ROOT / "presets" / "data", self.root / "custom")
        self.harness = make_app_service(
            registry=self.registry,
            state=AppState.IDLE,
            stub_settings=False,
            settings_path=self.root / "settings.json",
        )
        self.service = self.harness.service
        self.service.refresh_presets()
        self.updates = []
        self.service.set_ui_notifier(self.updates.append)
        self.window = Mock()
        self.window.create_file_dialog.return_value = None
        api = WebApi(self.service)
        api.bind_window(self.window)
        self.api = api
        self.window.destroy.side_effect = api._allow_close
        self.page = self.browser.new_page(
            viewport={"width": 480, "height": 297}, locale="zh-CN", device_scale_factor=self.device_scale_factor
        )
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.set_default_timeout(8000)
        methods = [
            name for name in dir(WebApi) if not name.startswith("_") and name != "bind_window"
        ]
        self.page.expose_function("dispatch", lambda name, *args: getattr(api, name)(*args))
        self.page.add_init_script(
            "window.pywebview = { api: Object.fromEntries("
            + repr(methods)
            + ".map(name => [name, (...args) => window.dispatch(name, ...args)])) };"
            + "window.addEventListener('DOMContentLoaded', async () => {"
            + "window.app.onStateUpdate(await window.pywebview.api.get_state()); });"
        )
        self.page.goto(self.url)
        self.page.locator(".card3d--active").first.wait_for()

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def navigate(self, page):
        self.page.locator(f'[data-page="{page}"]').click()
        self.page.locator(f"#page-{page}").wait_for()

    def choose_file(self, path):
        self.window.create_file_dialog.return_value = (str(path),)

    def flush_notifications(self):
        while self.updates:
            self.page.evaluate("state => window.app.onStateUpdate(state)", self.updates.pop(0))

    def save(self, name, *, copy=False):
        self.page.keyboard.press("Control+s")
        self.page.locator("#preset-name-input").fill(name)
        self.page.locator("#btn-save-copy" if copy else "#btn-save-confirm").click()
        self.page.locator("#page-draw").wait_for()

    def edit_first(self):
        self.navigate("canvas")
        self.page.locator("#btn-manage-presets").click()
        self.page.locator('[data-manage-action="edit"]').first.click()
        self.page.locator("#manage-presets-dialog").wait_for(state="hidden")

    def canvas_drag(self, start, end, steps=8):
        box = self.page.locator("#sketch-canvas").bounding_box()

        def move(point, count):
            self.page.mouse.move(
                box["x"] + point[0] * box["width"],
                box["y"] + point[1] * box["height"], steps=count,
            )

        move(start, 1)
        self.page.mouse.down()
        move(end, steps)
        self.page.mouse.up()
