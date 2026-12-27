from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .session import NashSession


APP_ITEMS = (
    ("Игры", (("Шахматы", "chess"), ("Понг", "pong"),
              ("Танчики", "tanks"), ("Крестики-нолики", "tic_tac_toe"),
              ("Змейка", "snake"))),
    ("Приложения", (("Почта", "mail"), ("Заметки", "notes"))),
)


class NashMainWindow(QMainWindow):
    """Shared window layout; each window owns its view of the active app."""

    def __init__(self, session: NashSession, view_mode: str = "user") -> None:
        if view_mode not in {"user", "nash"}:
            raise ValueError("view_mode must be 'user' or 'nash'")
        super().__init__()
        self.session = session
        self.view_mode = view_mode
        self._closing = False
        self._rendered_app_id: str | None = None
        self._workspace_widget: QWidget | None = None
        self.setWindowTitle("Nash — Пользователь" if view_mode == "user" else "Nash — Nash")
        self.resize(1440, 900)
        self.setMinimumSize(980, 640)
        self._build_ui()
        self.session.status_changed.connect(self._refresh_status)
        self.session.tick_received.connect(self._refresh_tick)
        self.session.event_received.connect(self._show_event)
        self._refresh_status()

    def _build_ui(self) -> None:
        root = QWidget(self)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(14, 14, 14, 14)
        root_layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("NASH")
        title.setObjectName("appTitle")
        subtitle = QLabel("Локальная экспериментальная среда")
        subtitle.setObjectName("muted")
        header.addWidget(title)
        header.addWidget(subtitle)
        header.addStretch(1)

        self.mode_label = QLabel("ОБЗОР ПОЛЬЗОВАТЕЛЯ" if self.view_mode == "user" else "СРЕДА NASH")
        self.mode_label.setObjectName("modeLabel")
        header.addWidget(self.mode_label)
        root_layout.addLayout(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_sidebar())
        splitter.addWidget(self._build_workspace())
        splitter.addWidget(self._build_right_panel())
        splitter.setSizes([220, 760, 340])
        root_layout.addWidget(splitter, 1)

        root_layout.addWidget(self._build_bottom_panel())
        root.setStyleSheet(self._style_sheet())
        self.setCentralWidget(root)

    def _build_sidebar(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 14, 12, 14)
        heading = QLabel("ПРОСТРАНСТВО")
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)

        self.app_list = QListWidget()
        self.app_list.setObjectName("appList")
        for group_name, entries in APP_ITEMS:
            group = QListWidgetItem(group_name.upper())
            group.setFlags(Qt.ItemFlag.NoItemFlags)
            group.setData(Qt.ItemDataRole.UserRole, None)
            self.app_list.addItem(group)
            for label, app_id in entries:
                item = QListWidgetItem("  " + label)
                item.setData(Qt.ItemDataRole.UserRole, app_id)
                self.app_list.addItem(item)
        self.app_list.currentItemChanged.connect(self._on_app_selected)
        layout.addWidget(self.app_list, 1)

        note = QLabel("Выбери приложение, чтобы открыть его в центральной области.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        return panel

    def _build_workspace(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 14, 14, 14)

        top = QHBoxLayout()
        self.active_app_label = QLabel("Рабочая область")
        self.active_app_label.setObjectName("sectionTitle")
        top.addWidget(self.active_app_label)
        top.addStretch(1)
        close_button = QPushButton("×")
        close_button.setObjectName("quietButton")
        close_button.setFixedSize(34, 30)
        close_button.setToolTip("Закрыть активное приложение")
        close_button.clicked.connect(self._clear_active_app)
        top.addWidget(close_button)
        layout.addLayout(top)

        self.workspace_panel = panel
        self.workspace_layout = QVBoxLayout()
        self.workspace_layout.setContentsMargins(0, 8, 0, 0)
        layout.addLayout(self.workspace_layout, 1)
        self._show_workspace_placeholder(
            "Выбери игру или приложение слева\n\n"
            "Здесь будет отображаться его интерфейс."
        )
        return panel

    def _show_workspace_placeholder(self, message: str) -> None:
        placeholder = QLabel(message, self.workspace_panel)
        placeholder.setObjectName("workspacePlaceholder")
        placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        placeholder.setWordWrap(True)
        self._workspace_widget = placeholder
        self.workspace_layout.addWidget(placeholder)

    def _replace_workspace_widget(self, widget: QWidget | None) -> None:
        old_widget = self._workspace_widget
        if old_widget is not None:
            self.workspace_layout.removeWidget(old_widget)
            old_widget.hide()
            old_widget.deleteLater()
        self._workspace_widget = None
        if widget is not None:
            self._workspace_widget = widget
            self.workspace_layout.addWidget(widget)

    def _build_right_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 10)

        self.right_tabs = QTabWidget()
        self.chat_view = QPlainTextEdit()
        self.chat_view.setReadOnly(True)
        self.chat_view.setPlainText("Чат с Nash будет подключён на следующем этапе.")
        self.chat_view.setObjectName("logView")
        self.right_tabs.addTab(self.chat_view, "Чат")

        if self.view_mode == "user":
            self.diary_view = QPlainTextEdit()
            self.diary_view.setReadOnly(True)
            self.diary_view.setPlainText("Личный дневник Nash появится после подключения системы памяти.")
            self.diary_view.setObjectName("logView")
            self.right_tabs.addTab(self.diary_view, "Дневник Nash")

            self.input_view = QPlainTextEdit()
            self.input_view.setReadOnly(True)
            self.input_view.setPlainText("Здесь будет обзор ввода Nash.")
            self.input_view.setObjectName("logView")
            self.right_tabs.addTab(self.input_view, "Наблюдение")
        layout.addWidget(self.right_tabs, 1)
        return panel

    def _build_bottom_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panel")
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(14, 9, 14, 9)

        self.keyboard_label = QLabel("Клавиатура Nash: ожидание")
        self.keyboard_label.setObjectName("muted")
        self.mouse_label = QLabel("Мышь Nash: ожидание")
        self.mouse_label.setObjectName("muted")
        layout.addWidget(self.keyboard_label)
        layout.addSpacing(18)
        layout.addWidget(self.mouse_label)
        layout.addStretch(1)

        self.active_status = QLabel("Приложение: нет")
        self.active_status.setObjectName("muted")
        self.queue_status = QLabel("Очередь: 0")
        self.queue_status.setObjectName("muted")
        self.tick_status = QLabel("Тики: 0")
        self.tick_status.setObjectName("muted")
        self.drop_status = QLabel("Пропуски: 0")
        self.drop_status.setObjectName("muted")
        layout.addWidget(self.active_status)
        layout.addWidget(self.queue_status)
        layout.addWidget(self.tick_status)
        layout.addWidget(self.drop_status)

        self.power_button = QPushButton("OFF")
        self.power_button.setObjectName("powerOff")
        self.power_button.setCheckable(True)
        self.power_button.setChecked(False)
        self.power_button.setFixedSize(92, 38)
        self.power_button.setToolTip("OFF блокирует выполнение действий Nash")
        self.power_button.toggled.connect(self._on_power_toggled)
        layout.addWidget(self.power_button)
        return panel

    def _on_app_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        app_id = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        if app_id:
            self.session.set_active_app(app_id)

    def _clear_active_app(self) -> None:
        self.session.set_active_app(None)

    def _on_power_toggled(self, enabled: bool) -> None:
        changed = self.session.set_enabled(enabled)
        if enabled and not changed:
            if self.session.coordinator.is_paused:
                self.power_button.blockSignals(True)
                self.power_button.setChecked(False)
                self.power_button.blockSignals(False)
        self._refresh_status()

    def _refresh_status(self) -> None:
        paused = self.session.coordinator.is_paused
        self.power_button.blockSignals(True)
        self.power_button.setChecked(not paused)
        self.power_button.setText("ON" if not paused else "OFF")
        self.power_button.setObjectName("powerOn" if not paused else "powerOff")
        self.power_button.style().unpolish(self.power_button)
        self.power_button.style().polish(self.power_button)
        self.power_button.blockSignals(False)
        app_id = self.session.active_app_id
        self._sync_active_app_ui(app_id)
        self.active_status.setText(f"Приложение: {app_id or 'нет'}")
        self.queue_status.setText(f"Очередь: {self.session.coordinator.queued_count}")
        self.drop_status.setText(
            f"Пропуски: {self.session.coordinator.dropped_tick_count}"
        )

    def _find_app_label(self, app_id: str) -> str:
        for _group, entries in APP_ITEMS:
            for label, candidate_id in entries:
                if candidate_id == app_id:
                    return label
        return app_id

    def _sync_active_app_ui(self, app_id: str | None) -> None:
        selected_item = None
        if app_id is not None:
            for index in range(self.app_list.count()):
                item = self.app_list.item(index)
                if item.data(Qt.ItemDataRole.UserRole) == app_id:
                    selected_item = item
                    break

        blocker = QSignalBlocker(self.app_list)
        self.app_list.setCurrentItem(selected_item)
        del blocker

        if app_id == self._rendered_app_id:
            return

        self._rendered_app_id = app_id
        if app_id is None:
            self.active_app_label.setText("Рабочая область")
            self._replace_workspace_widget(None)
            self._show_workspace_placeholder(
                "Выбери игру или приложение слева\n\n"
                "Здесь будет отображаться его интерфейс."
            )
            self._set_nash_input_root(None)
            return

        title = self._find_app_label(app_id)
        self.active_app_label.setText(title)
        if self.session.application_registry.contains(app_id):
            widget = self.session.application_registry.create_widget(
                app_id, self.session.application_context, self.workspace_panel
            )
            self._replace_workspace_widget(widget)
            self._set_nash_input_root(widget)
        else:
            self._replace_workspace_widget(None)
            self._show_workspace_placeholder(
                f"{title}\n\nМодуль приложения пока не подключён."
            )
            self._set_nash_input_root(None)

    def _set_nash_input_root(self, widget: QWidget | None) -> None:
        if self.view_mode == "nash" and not self._closing:
            self.session.set_input_root(widget)

    def _refresh_tick(self, tick_index: int) -> None:
        self.tick_status.setText(f"Тики: {tick_index}")
        self.queue_status.setText(f"Очередь: {self.session.coordinator.queued_count}")
        self.drop_status.setText(
            f"Пропуски: {self.session.coordinator.dropped_tick_count}"
        )

    def _show_event(self, event: object) -> None:
        event_type = getattr(event, "type", "event")
        payload = getattr(event, "payload", {})
        self.chat_view.appendPlainText(f"[{event_type}] {payload}")

    def closeEvent(self, event: QCloseEvent) -> None:
        self._closing = True
        if self.view_mode == "nash":
            self.session.set_input_root(None)
        event.accept()

    @staticmethod
    def _style_sheet() -> str:
        return """
        QWidget { background: #101318; color: #e7eaf0; font-size: 13px; }
        QFrame#panel { background: #181d25; border: 1px solid #29313d; border-radius: 12px; }
        QLabel#appTitle { font-size: 23px; font-weight: 800; letter-spacing: 3px; color: #f3f5f8; }
        QLabel#muted { color: #8f9aaa; }
        QLabel#modeLabel, QLabel#sectionTitle { color: #dce2eb; font-weight: 700; }
        QLabel#modeLabel { color: #e05b61; letter-spacing: 1px; }
        QListWidget { background: transparent; border: 0; outline: 0; }
        QListWidget::item { padding: 9px 7px; border-radius: 7px; }
        QListWidget::item:selected { background: #34303a; color: #ffffff; }
        QListWidget::item:hover { background: #252c36; }
        QTabWidget::pane { border: 1px solid #303947; border-radius: 7px; }
        QTabBar::tab { background: #202630; color: #9da8b7; padding: 9px 10px; }
        QTabBar::tab:selected { background: #34303a; color: #ffffff; }
        QPlainTextEdit, QLineEdit { background: #12171e; border: 1px solid #2c3542; border-radius: 7px; padding: 8px; }
        QLabel#workspacePlaceholder { color: #7f8a99; background: #12171e; border: 1px dashed #35404e; border-radius: 10px; }
        QPushButton { background: #29313d; border: 1px solid #3a4655; border-radius: 7px; padding: 7px 12px; }
        QPushButton:hover { background: #374252; }
        QPushButton#quietButton { font-size: 20px; padding: 0; }
        QPushButton#powerOff { background: #3a2024; border: 1px solid #8e3d45; color: #ff9ba1; font-weight: 800; }
        QPushButton#powerOn { background: #1d3b31; border: 1px solid #3e9674; color: #9ce3c2; font-weight: 800; }
        """
