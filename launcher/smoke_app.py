import sys, os, numpy, cv2
from PIL import Image
from PySide6.QtWidgets import QApplication, QLabel
from PySide6.QtCore import QTimer
from PySide6.QtSvg import QSvgRenderer
app = QApplication(sys.argv)
w = QLabel("smoke ok"); w.show()
def done():
    with open(os.path.join(os.path.dirname(sys.executable), "smoke_ok.txt"), "w") as f:
        f.write(f"ok cv2={cv2.__version__} pil={Image.__version__}\n")
        f.write("argv=" + repr(sys.argv[1:]) + "\ncwd=" + os.getcwd() + "\n")
    app.quit()
QTimer.singleShot(1500, done)
app.exec()
