"""程序入口：运行 `python main.py` 即可启动桌面小狗。"""

import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from pet_stats import StatsStore
from pet_window import PetWindow, create_dog_icon


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("DouDouPet")
    app.setOrganizationName("WorkBuddy")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(create_dog_icon())

    pet = PetWindow(StatsStore())
    app.aboutToQuit.connect(pet.save_stats)
    pet.show()
    QTimer.singleShot(700, pet.greet)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
