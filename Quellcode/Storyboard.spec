# How to build: see README.md
a = Analysis(['storyboard.py'], datas=[('storyboard.ico', '.')], excludes=['tkinter', 'PySide6.QtNetwork', 'PySide6.QtQml', 'PySide6.QtQuick'])
# The software OpenGL fallback is big and unused, and of Qt's translations only German is needed.
a.binaries = [b for b in a.binaries if not b[0].lower().endswith('opengl32sw.dll')]
a.datas = [d for d in a.datas if 'translations' not in d[0] or 'qtbase_de' in d[0]]
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name='Storyboard', icon='storyboard.ico', console=False, upx=False)
COLLECT(exe, a.binaries, a.datas, name='Storyboard', upx=False)
