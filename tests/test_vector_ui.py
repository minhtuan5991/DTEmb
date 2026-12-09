from muitheu.models import Settings
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication

from muitheu.samples import holes
from muitheu.theme import configure_app
from muitheu.ui import MainWindow
from muitheu.vector_ui import VectorDialog
from muitheu.vectorize import vectorize_image


def test_vector_tool_is_optional_and_close_does_not_edit_main(qtbot, tmp_path):
    configure_app(QApplication.instance())
    source = tmp_path/"Mẫu gốc.png"
    holes().save(source)
    window = MainWindow(source, demo=False)
    window.apply_settings(Settings())
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    qtbot.waitUntil(window.export_button.isEnabled, timeout=25000)
    plan, settings, token = window.plan, window.settings(), window.token
    observed = []
    closer = QTimer()
    closer.setInterval(20)
    def close_when_ready():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, VectorDialog) and dialog.export_button.isEnabled():
            observed.append(dialog.result.color_count)
            dialog.reject()
            closer.stop()
    closer.timeout.connect(close_when_ready)
    closer.start()
    fallback = QTimer()
    fallback.setSingleShot(True)
    fallback.timeout.connect(lambda: QApplication.activeModalWidget().reject() if QApplication.activeModalWidget() else None)
    fallback.start(20000)
    window.open_vector_dialog()
    closer.stop()
    fallback.stop()
    assert observed == [2]
    assert window.plan is plan
    assert window.settings() == settings and window.token == token
    assert window.artwork.vector_info == {}
    window.dirty = False
    window.close()


def test_apply_is_explicit_and_vector_preview_tracks_latest_settings(qtbot, tmp_path):
    result = vectorize_image(holes())
    dialog = VectorDialog(result.artwork)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.export_button.isEnabled, timeout=20000)
    dialog.width_spin.setValue(100)
    assert not dialog.export_button.isEnabled()
    qtbot.waitUntil(dialog.export_button.isEnabled, timeout=20000)
    assert dialog.result.settings.width_mm == 100
    assert not dialog.use_result
    dialog.apply_button.click()
    assert dialog.use_result
    main = MainWindow(demo=False)
    main.apply_settings(Settings())
    qtbot.addWidget(main, before_close_func=lambda widget: setattr(widget, "dirty", False))
    main.show()
    main.hoop_combo.setCurrentIndex(2)
    main.apply_vector_result(dialog.result)
    qtbot.waitUntil(main.export_button.isEnabled, timeout=25000)
    assert main.artwork.vector_info["colors"] == 2
    assert main.plan.settings.width_mm == 100
    assert main.dirty
    main.project_path = tmp_path/"Vector được áp dụng.muitheu"
    assert main.save()
    main.dirty = False
    main.close()
