from muitheu.models import Settings
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFocusEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget
import pytest

from muitheu.widgets import FocusedComboBox, FocusedDoubleSpinBox, FocusedSpinBox
from muitheu.theme import configure_app


def wheel(widget, delta=120):
    event = QWheelEvent(QPointF(widget.rect().center()), QPointF(widget.mapToGlobal(widget.rect().center())),
                        QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)
    return event


@pytest.mark.parametrize("kind", [FocusedDoubleSpinBox, FocusedSpinBox, FocusedComboBox])
def test_wheel_requires_click_and_does_not_rearm_on_hover(qtbot, kind):
    configure_app(QApplication.instance())
    host = QWidget()
    layout = QVBoxLayout(host)
    field = kind()
    if isinstance(field, FocusedComboBox):
        field.addItems(["Một", "Hai", "Ba"])
        field.setCurrentIndex(1)
        read = field.currentIndex
    else:
        field.setRange(0, 20)
        field.setValue(5)
        read = field.value
    layout.addWidget(field)
    qtbot.addWidget(host)
    host.show()
    host.activateWindow()
    qtbot.waitUntil(host.isActiveWindow)
    field.setFocus()  # Programmatic/initial focus must not authorize wheel editing.
    qtbot.waitUntil(field.hasFocus)
    value = read()
    wheel(field)
    assert read() == value
    target = field.lineEdit() if not isinstance(field, FocusedComboBox) else field
    qtbot.mouseClick(target, Qt.MouseButton.LeftButton)
    if isinstance(field, FocusedComboBox):
        field.hidePopup()
        field.setFocus()
        qtbot.mouseClick(field, Qt.MouseButton.LeftButton)
        field.hidePopup()
    value = read()
    assert field._wheel_armed
    wheel(field)
    assert read() != value
    value = read()
    QApplication.sendEvent(field, QEvent(QEvent.Type.Leave))
    QApplication.sendEvent(field, QEvent(QEvent.Type.Enter))
    wheel(field)
    assert read() == value
    QApplication.sendEvent(field, QFocusEvent(QEvent.Type.FocusOut))
    wheel(field)
    assert read() == value
    host.close()


def test_wheel_over_parameter_scrolls_panel_without_changing_design(qtbot, tmp_path):
    from muitheu.samples import holes
    from muitheu.ui import MainWindow
    source = tmp_path/"Mẫu thử.png"
    holes().save(source)
    window = MainWindow(source, demo=False)
    window.apply_settings(Settings())
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.resize(1024, 660)
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.export_button.isEnabled, timeout=25000)
    window.advanced_section.toggle.click()
    qtbot.waitUntil(lambda: not window.area_spin.visibleRegion().isEmpty())
    scroll = window.sidebar.findChild(QScrollArea)
    scroll.verticalScrollBar().setValue(0)
    QApplication.processEvents()
    field = window.angle_spin
    field.clearFocus()
    before_value, before_token = field.value(), window.token
    before_scroll = scroll.verticalScrollBar().value()
    qtbot.mouseMove(field)
    wheel(field, -120)
    QApplication.processEvents()
    assert field.value() == before_value
    assert window.token == before_token
    assert scroll.verticalScrollBar().value() > before_scroll
    window.dirty = False
    window.close()
