"""Exercise the real theme actions and settings with a disposable Qt profile."""
from test_queue_filters_ui import app, qt, window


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
        palettes.add(qt.palette().window().color().name())
        assert not win.speed_graph.grab().isNull()
    assert len(palettes) == len(app.AVAILABLE_THEMES)
    win.hide()
    win.deleteLater()


if __name__ == "__main__":
    test_theme_switch_and_restore()
    print("ok  test_theme_switch_and_restore")
