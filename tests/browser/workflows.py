"""Real DOM/bridge tests. Run separately with python -m unittest tests.browser.workflows."""

import json
import math
from datetime import datetime
from unittest.mock import patch

from playwright.sync_api import expect

from core.draw_controller import DrawOutcome, DrawResult
from core.draw_path import iter_stroke_screen_points
from core.history import HistoryEntry
from core.preset_fit import fit_scale_for_preset
from core.transform import TransformState
from gui.state import AppState
from tests.browser.harness import BrowserCase
from tests.support import write_preset


class DesktopWorkflows(BrowserCase):
    def test_small_polyline_steps_keep_both_endpoints_in_the_card(self):
        paths = self.page.evaluate("""() => [1e-8, 1, 10000].map(size =>
          window.PresetPreview.buildPreviewSvg([{
            points: Array.from({length: 81}, (_, i) => [(i - 40) * size / 40, 0])
          }]))""")
        self.assertEqual(len(set(paths)), 1)
        self.assertIn("M6.00,24.00", paths[0])
        self.assertIn("L42.00,24.00", paths[0])

    def test_curve_renderer_keeps_partial_ellipse_tips_and_arc_starts(self):
        extents = self.page.evaluate("""() => [0, -20, 340].map(startAngle => {
          const points = window.CurveEngine.flattenStroke([
            {type: "move", to: [0, 0]},
            {type: "ellipse", center: [0, 0], rx: 100, ry: 0.1, startAngle, endAngle: 70}
          ], 0.75, Infinity);
          return Math.max(...points.map(p => p[0]));
        })""")
        self.assertEqual(extents, [100, 100, 100])

    def test_curve_preview_preserves_geometry_at_small_and_large_scales(self):
        previews = self.page.evaluate("""() => [0.001, 1, 10000].map(size =>
          window.PresetPreview.buildPreviewSvg([{segments: [
            {type: "move", to: [0, 0]},
            {type: "quadraticBezier", c: [size, 0], to: [0, 0]},
          ]}]))""")
        self.assertEqual(len(set(previews)), 1)
        self.assertIn("L42.00,24.00", previews[0])

    def test_settings_survive_a_new_view_without_local_storage(self):
        page = self.page
        self.navigate("settings")
        page.locator(".switch-track").click()
        page.wait_for_function("!currentState.topmost")
        page.locator(".draw-button-option").first.click()
        page.wait_for_function("currentState.drawButton === 'left'")
        page.locator('[data-theme-value="silent"]').click()
        page.wait_for_function("currentState.previewColor === '#55B979'")
        self.harness.overlay.set_color.assert_called_with("#55B979")
        self.assertFalse(self.window.on_top)
        page.evaluate("localStorage.clear()")
        page.reload()
        page.locator(".card3d--active").first.wait_for()
        self.navigate("settings")
        expect(page.locator("#topmost-switch")).not_to_be_checked()
        expect(page.locator('input[name="draw-button"][value="left"]')).to_be_checked()
        expect(page.locator('[data-theme-value="silent"]')).to_have_attribute("aria-pressed", "true")
        jokes = page.evaluate("""() => [0, 12, 23, 24].map(hour =>
          window.DailyJoke.getToday(new Date(2026, 11, 31, hour)))""")
        self.assertEqual(len(set(jokes[:3])), 1)
        self.assertNotEqual(jokes[2], jokes[3])

    def test_keyboard_search_and_confirm_exact_card(self):
        page = self.page
        initial = self.service.selected_preset
        page.keyboard.press("Control+f")
        search = page.locator("#search-input")
        search.fill("空无此物")
        expect(page.locator("#search-results")).to_contain_text("没有匹配")
        search.fill("猎手")
        page.keyboard.press("ArrowDown")
        match = page.locator('.search-result[aria-selected="true"] strong').inner_text()
        page.keyboard.press("Enter")
        expect(page.locator("#selection-name")).to_have_text(match)
        self.assertNotEqual(match, initial.name)
        self.assertEqual(self.service.app_state, AppState.IDLE)
        # Simulate a late wheel selection from a previous card.
        self.service.select_preset(initial.id)
        page.keyboard.press("Enter")
        expect(page.locator("#btn-stop")).to_be_enabled()
        self.assertEqual(self.service.selected_preset.name, match)
        self.assertEqual(self.service.app_state, AppState.READY)
        expect(page.locator('[data-page="canvas"]')).to_be_disabled()
        expect(page.locator("#scale-hint")).to_contain_text("Esc")
        self.service._on_rotation(15)
        self.service._on_scale(1.1)
        self.flush_notifications()
        expect(page.locator("#selection-name")).to_contain_text("110% · 15°")
        page.locator("#btn-stop").click()
        expect(page.locator("#btn-preview")).to_be_visible()
        self.assertEqual(self.service.app_state, AppState.IDLE)
        self.harness.overlay.hide.assert_called_once()

    def test_wheel_progress_history_and_late_notifications(self):
        page = self.page
        page.emulate_media(reduced_motion="reduce")
        card = page.locator(".card3d--active")
        card.hover()
        page.mouse.wheel(0, 100)
        expect(card).to_have_attribute("data-index", "1")
        card.click()
        expect(page.locator("#btn-stop")).to_be_enabled()
        self.service._on_anchor((600, 400))
        self.service._on_progress(1, len(self.service.selected_preset.strokes))
        self.flush_notifications()
        expect(page.locator("#selection-name")).to_contain_text("正在绘制 · 1 /")
        stale_state = self.service.get_state()
        page.locator("#btn-stop").click()
        expect(page.locator("#btn-stop")).to_be_disabled()
        self.harness.controller.cancel.assert_called_once()
        title = '画 <示例> "线"'
        self.harness.controller.history.list_entries.return_value = [
            HistoryEntry(datetime.now(), title, (0, 0), 1.0, 0, "", "已取消", 0.9)
        ]
        self.service._on_draw_finish(DrawResult(DrawOutcome.CANCELLED, 0.9))
        self.flush_notifications()
        page.evaluate("state => window.app.onStateUpdate(state)", stale_state)
        expect(page.locator("#btn-preview")).to_be_visible()
        self.navigate("history")
        expect(page.locator(".history-name")).to_have_text(title)
        expect(page.locator(".history-status")).to_have_text("已取消")

    def test_high_resolution_wheel_accumulates_and_reverses(self):
        page = self.page
        indices = page.evaluate("""() => {
          const target = document.getElementById("wheel-root");
          return [10, 30, 59, 1, 201, -99, -1, -200, -100].map(delta => {
            target.dispatchEvent(new WheelEvent("wheel", {
              deltaY: delta / devicePixelRatio, cancelable: true,
            }));
            return wheelMenu.targetIndex;
          });
        }""")
        self.assertEqual(indices, [0, 0, 0, 1, 3, 3, 2, 0, -1])
        expect(page.locator(".card3d--active")).to_have_attribute("data-index", "19")

    def test_layout_minimum_default_and_larger(self):
        page = self.page
        for width, height in ((384, 237), (480, 297), (760, 440)):
            page.set_viewport_size({"width": width, "height": height})
            self.navigate("draw")
            active = page.locator(".card3d--active").bounding_box()
            sidebar = page.locator(".thumbnail-nav").bounding_box()
            self.assertLess(active["x"] + active["width"], sidebar["x"])
            self.assertLess(active["y"] + active["height"], height - 40)
            self.assertTrue(page.locator(".thumbnail-nav").evaluate(
                "(el) => el.scrollHeight <= el.clientHeight"
            ))
            self.navigate("canvas")
            self.assertGreater(page.locator("#sketch-canvas").bounding_box()["height"], height - 50)
            self.navigate("settings")
            for control in ("about", "daily-joke"):
                page.locator("#btn-" + control).click()
                button = page.locator("#btn-" + control + "-close")
                box = button.bounding_box()
                self.assertLessEqual(box["y"] + box["height"], height)
                button.click()

    def test_clear_erase_restore_resize_and_save(self):
        page = self.page
        self.navigate("canvas")
        self.canvas_drag((0.15, 0.5), (0.85, 0.5), steps=2)
        # The eraser crosses the line in just one event, with no sample on it.
        page.keyboard.press("e")
        self.canvas_drag((0.5, 0.1), (0.5, 0.9), steps=1)
        self.assertEqual(page.evaluate("canvasEditor.strokes.length"), 2)
        page.keyboard.press("Control+z")
        self.assertEqual(page.evaluate("canvasEditor.strokes.length"), 1)
        page.keyboard.press("Control+Shift+z")
        self.assertEqual(page.evaluate("canvasEditor.strokes.length"), 2)
        page.keyboard.press("b")
        self.canvas_drag((0.5, 0.2), (0.8, 0.9))
        before = page.evaluate("canvasEditor.buildPayload('test')")
        page.locator("#btn-canvas-clear").click()
        expect(page.locator("#btn-canvas-save")).to_be_disabled()
        page.set_viewport_size({"width": 750, "height": 263})
        page.keyboard.press("Control+z")
        self.assertEqual(page.evaluate("canvasEditor.buildPayload('test')"), before)
        self.save("横线和斜线")
        self.registry.reload()
        saved = self.registry.get_editable_custom_preset(self.service.selected_preset.id)
        self.assertEqual(saved.name, "横线和斜线")
        self.assertEqual(len(saved.strokes), 3)
        self.assertTrue(self.registry.preview_path(saved.id).is_file())
        self.navigate("canvas")
        expect(page.locator("#btn-canvas-undo")).to_be_disabled()
        expect(page.locator("#btn-canvas-save")).to_be_disabled()

    def test_short_svg_arc_survives_editable_canvas_save_and_drawing_at_max_zoom(self):
        self.navigate("canvas")
        svg = self.root / "弧线.svg"
        svg.write_text('<svg><path fill="none" stroke="black" d="M0 -20 A1000 100 0 0 1 0 20"/></svg>')
        self.choose_file(svg)
        self.page.locator("#btn-canvas-upload-svg").click()
        expect(self.page.locator("#btn-canvas-save")).to_be_enabled()
        self.save("短弧")
        preset = self.registry.get_editable_custom_preset(self.service.selected_preset.id)
        [stroke] = preset.strokes
        transform = TransformState(fit_scale=fit_scale_for_preset(preset, 1920, 1080), zoom=2)
        points = list(iter_stroke_screen_points(stroke.segments, (0, 0), transform, .5))
        scale = 960 / 40
        width = scale * 1000 * (1 - math.sqrt(.96))
        xs = [x for x, y in points]
        self.assertAlmostEqual(max(xs) - min(xs), width, delta=.1)
        for x, y in points:
            expected = scale * 1000 * (math.sqrt(1 - (y / scale / 100) ** 2) - math.sqrt(.96))
            self.assertAlmostEqual(x + width / 2, expected, delta=.75)

    def test_edit_and_svg_replacement_do_not_overwrite_original(self):
        page = self.page
        self.navigate("canvas")
        self.canvas_drag((0.2, 0.3), (0.8, 0.7))
        self.save("原画")
        source = self.service.selected_preset.id
        original = self.root / "custom" / f"{source}.json"
        untouched = original.read_bytes()
        self.edit_first()
        save = page.locator("#btn-canvas-save")
        expect(save).to_have_text("保存更改")
        page.locator("#btn-canvas-clear").click()
        expect(save).to_have_text("保存预设")
        page.keyboard.press("Control+z")
        expect(save).to_have_text("保存更改")
        svg = self.root / "新图.svg"
        svg.write_text('<svg><circle cx="20" cy="30" r="15" fill="none" stroke="black"/></svg>')
        self.choose_file(svg)
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#btn-canvas-upload-svg").click()
        expect(save).to_have_text("保存预设")
        page.keyboard.press("Control+z")
        expect(save).to_have_text("保存更改")
        page.keyboard.press("Control+y")
        page.keyboard.press("Control+s")
        expect(page.locator("#preset-name-input")).to_have_value("新图")
        page.locator("#btn-save-confirm").click()
        expect(page.locator("#selection-name")).to_have_text("新图")
        self.assertNotEqual(source, self.service.selected_preset.id)
        self.assertEqual(original.read_bytes(), untouched)

    def test_save_as_copy_then_rename_and_delete(self):
        page = self.page
        page.set_viewport_size({"width": 384, "height": 237})
        self.navigate("canvas")
        self.canvas_drag((0.2, 0.3), (0.8, 0.7))
        self.save("原画")
        original_id = self.service.selected_preset.id
        self.edit_first()
        self.canvas_drag((0.2, 0.7), (0.8, 0.3))
        self.save("副本", copy=True)
        self.assertEqual(len(self.registry.get_editable_custom_preset(original_id).strokes), 1)
        self.assertEqual(len(self.service.selected_preset.strokes), 2)
        self.navigate("canvas")
        page.locator("#btn-manage-presets").click()
        row = page.locator(f'[data-preset-id="{original_id}"]')
        row.locator('[data-manage-action="rename-start"]').click()
        field = row.locator("input")
        field.fill("  ")
        field.press("Enter")
        expect(page.locator("#manage-message")).to_contain_text("不能为空")
        field.fill('新名字 <"好">')
        field.press("Enter")
        expect(row.locator(".managed-preset__name")).to_have_text('新名字 <"好">')
        row.locator('[data-manage-action="delete-start"]').click()
        row.locator('[data-manage-action="delete-confirm"]').click()
        expect(row).to_have_count(0)
        page.locator("#btn-manage-close").click()
        self.registry.reload()
        self.assertFalse(self.registry.is_custom(original_id))

    def test_json_import_duplicate_message_and_vector_fallback(self):
        page = self.page
        path = write_preset(self.root, "手绘样例", tags=["画布"])
        self.choose_file(path)
        self.navigate("canvas")
        page.locator("#btn-manage-presets").click()
        page.locator("#btn-import-json").click()
        expect(page.locator("#selection-name")).to_have_text("手绘样例")
        expect(page.locator(".card3d--active svg path")).to_have_count(1)
        self.navigate("canvas")
        page.locator("#btn-manage-presets").click()
        expect(page.locator(".managed-preset svg")).to_be_visible()
        page.locator("#btn-import-json").click()
        expect(page.locator("#manage-message")).to_contain_text("已存在")
        expect(page.locator(".managed-preset")).to_have_count(1)
        backup = self.root / "备份.json"
        self.window.create_file_dialog.return_value = str(backup)
        page.locator('[data-manage-action="export"]').click()
        expect(page.locator("#manage-message")).to_contain_text("已导出")
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8"))["id"], "手绘样例")
        page.locator("#btn-manage-close").click()
        self.edit_first()
        self.save("更新后")
        self.assertEqual(self.service.selected_preset.id, "手绘样例")
        self.assertEqual(self.registry.get_editable_custom_preset("手绘样例").name, "更新后")

    def test_failed_save_keeps_draft_and_close_can_be_cancelled(self):
        page = self.page
        self.navigate("canvas")
        self.canvas_drag((0.1, 0.3), (0.9, 0.6))
        page.keyboard.press("Control+s")
        field = page.locator("#preset-name-input")
        field.fill("我的草稿")
        # Keyboard shortcuts must leave a name being edited alone.
        field.press("e")
        self.assertEqual(page.locator("#sketch-canvas").get_attribute("data-tool"), "draw")
        with patch.object(self.registry, "create_canvas_preset", side_effect=OSError("磁盘已满")):
            page.locator("#btn-save-confirm").click()
            expect(page.locator("#preset-name-error")).to_contain_text("磁盘已满")
        page.keyboard.press("Escape")
        self.window.create_confirmation_dialog.return_value = False
        page.locator("#btn-close").click()
        self.window.create_confirmation_dialog.assert_called_once()
        self.save("再次保存")
        self.assertEqual(self.service.selected_preset.name, "再次保存")
        self.assertFalse(self.api._has_draft)

    def test_cleared_canvas_still_has_recoverable_draft(self):
        page = self.page
        self.navigate("canvas")
        self.canvas_drag((0.1, 0.2), (0.6, 0.75))
        self.save("原件")
        self.navigate("canvas")
        self.canvas_drag((0.3, 0.1), (0.9, 0.8))
        page.locator("#btn-canvas-clear").click()
        expect(page.locator("#btn-canvas-save")).to_be_disabled()
        self.assertTrue(self.api._has_draft)
        self.window.create_confirmation_dialog.return_value = False
        page.locator("#btn-close").click()
        self.window.create_confirmation_dialog.assert_called_once()
        page.locator("#btn-manage-presets").click()
        page.once("dialog", lambda dialog: dialog.dismiss())
        page.locator('[data-manage-action="edit"]').first.click()
        expect(page.locator("#manage-presets-dialog")).to_be_visible()
        page.locator("#btn-manage-close").click()
        page.keyboard.press("Control+z")
        expect(page.locator("#btn-canvas-save")).to_be_enabled()

    def test_declining_svg_import_preserves_redo_only_draft(self):
        page = self.page
        self.navigate("canvas")
        self.canvas_drag((0.1, 0.2), (0.6, 0.75))
        original = page.evaluate("canvasEditor.strokes")
        page.keyboard.press("Control+z")
        expect(page.locator("#btn-canvas-save")).to_be_disabled()
        expect(page.locator("#btn-canvas-redo")).to_be_enabled()
        svg = self.root / "replacement.svg"
        svg.write_text('<svg><path d="M1 2L3 4"/></svg>')
        self.choose_file(svg)
        page.once("dialog", lambda dialog: dialog.dismiss())
        page.locator("#btn-canvas-upload-svg").click()
        self.window.create_file_dialog.assert_not_called()
        page.keyboard.press("Control+y")
        self.assertEqual(page.evaluate("canvasEditor.strokes"), original)

    def test_enter_after_wheel_and_category_click_confirms_the_visible_card(self):
        page = self.page
        page.emulate_media(reduced_motion="reduce")
        self.navigate("canvas")
        self.navigate("draw")
        page.locator(".card3d--active").hover()
        page.mouse.wheel(0, 100)
        expect(page.locator(".card3d--active")).to_have_attribute("data-index", "1")
        for input_type in ("wheel", "category"):
            if input_type == "category":
                page.locator(".thumbnail-nav__header").last.click()
            expect(page.locator(".stage")).to_be_focused()
            expected = page.evaluate("wheelMenu.selectedCard.id")
            page.keyboard.press("Enter")
            expect(page.locator("#btn-stop")).to_be_enabled()
            self.assertEqual(self.service.selected_preset.id, expected)
            page.locator("#btn-stop").click()
            expect(page.locator("#btn-preview")).to_be_visible()
