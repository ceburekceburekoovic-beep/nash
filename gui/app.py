from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .main_window import NashMainWindow
from .session import NashSession


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Nash")
    app.setQuitOnLastWindowClosed(True)

    session = NashSession()
    user_window = NashMainWindow(session, view_mode="user")
    nash_window = NashMainWindow(session, view_mode="nash")

    app.aboutToQuit.connect(session.shutdown)
    session.start()
    user_window.move(40, 60)
    nash_window.move(760, 60)
    user_window.show()
    nash_window.show()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
