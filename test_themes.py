"""Exercise the real theme actions and settings with a disposable Qt profile."""
import re
from unittest.mock import patch

from test_queue_filters_ui import app, qt, window


def contrast(a, b):
    def luminance(color):
        channels = app.QColor(color).getRgbF()[:3]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055)**2.4 for v in channels]
        return sum(v * w for v, w in zip(linear, (.2126, .7152, .0722)))
    low, high = sorted((luminance(a), luminance(b)))
    return (high + .05) / (low + .05)


def test_settings_directory_and_rate():
    win = window()
    dialog = app.SettingsDialog({"bandwidth_limit": 1}, win)
    assert dialog.bandwidth_spinbox.value() == 1049
    assert app.bandwidth_bytes(dialog.get_updated_settings()) == 1024**2
    dialog.bandwidth_spinbox.setValue(512)
    saved = app.user_stats.validate_settings(dialog.get_updated_settings())
    assert app.bandwidth_bytes(saved) == 512000
    with patch.object(app.QMessageBox, "question", return_value=app.QMessageBox.StandardButton.Yes), \
            patch.object(app, "download_directory", return_value="/fixture/custom"):
        dialog.reset_to_defaults()
    assert dialog.dir_input.text() == "/fixture/custom"
    assert app.bandwidth_bytes(dialog.get_updated_settings()) == 0
    dialog.deleteLater()
    win.deleteLater()


def test_theme_switch_and_restore():
    win = window()
    win.show()
    palettes = set()
    for name in app.AVAILABLE_THEMES:
        win.theme_actions[name].trigger()
        qt.processEvents()
        assert win.theme_actions[name].isChecked()
        assert app.load_settings()["theme"] == name
        assert app.user_stats.validate_settings({"theme": name})["theme"] == name
        dialog = app.SettingsDialog(win.settings.copy(), win)
        assert dialog.theme_combo.currentText() == name
        assert dialog.get_updated_settings()["theme"] == name
        dialog.deleteLater()
        assert win.minimumSizeHint().width() <= 900, win.minimumSizeHint()
        for button in ("primaryBtn", "successBtn"):
            rules = qt.styleSheet().split("QPushButton#" + button + " {", 1)[1].split("}")[0]
            bg = re.search(r"background-color: (#[a-f0-9]+)", rules)[1]
            fg = re.search(r"\scolor: (#[a-f0-9]+)", rules)[1]
            assert contrast(bg, fg) >= 4.5, (name, button, bg, fg)
        palette = qt.palette()
        assert contrast(palette.highlight().color(), palette.highlightedText().color()) >= 4.5
        dark = palette.window().color().lightness() < 128
        trough = "#1c222c" if dark else "#e2e8f0"
        for colors in app._PROGRESS_FILLS.values():
            fill = colors[0 if dark else 1]
            assert contrast(fill, trough) >= 3
            assert contrast(fill, "#0f172a" if dark else "#ffffff") >= 4.5
        indicator = qt.styleSheet().split("QCheckBox::indicator:enabled {")[1].split("}")[0]
        border = re.search(r"solid (#[a-f0-9]+)", indicator)[1]
        assert contrast(border, palette.window().color()) >= 3
        assert contrast(app._PROGRESS_BORDERS[0 if dark else 1], palette.window().color()) >= 3
        for control in ("QCheckBox", "QTreeWidget", "QRadioButton"):
            rules = qt.styleSheet().split(control + "::indicator:checked {")[1].split("}")[0]
            color = re.search(r"background-color: (#[a-f0-9]+)", rules)[1]
            assert contrast(color, palette.window().color()) >= 3, (name, control, color)
            assert contrast(color, "#ffffff") >= 3, (name, control, color)
        win.tree.setFocus()
        qt.processEvents()
        before = win.start_btn.grab().toImage()
        win.start_btn.setFocus()
        qt.processEvents()
        assert before != win.start_btn.grab().toImage(), name
        palettes.add(qt.palette().window().color().name())
        assert not win.speed_graph.grab().isNull()
    assert len(palettes) == len(app.AVAILABLE_THEMES)
    win.hide()
    win.deleteLater()


if __name__ == "__main__":
    test_settings_directory_and_rate()
    print("ok  test_settings_directory_and_rate")
    test_theme_switch_and_restore()
    print("ok  test_theme_switch_and_restore")
