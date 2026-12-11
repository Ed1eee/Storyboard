# Storyboard

A Windows desktop app for visual storyboards of any kind: a game, a film, a book or whatever you have in mind. Scenes, characters and chapters are cards on a star map that you connect like a mind map.

![Storyboard with two scenes, two characters and a chapter](docs/screenshot.png)

## Features

- **Scenes and characters** with as many pictures as you like, resizable and linked by dragging
- **Character names are recognized** in every text and highlighted; a click opens that character next to the text
- **Chapters** you fly into, each with its own map
- **All characters in one place**, whichever chapter they belong to
- **Text formatting** for selected words, and adjustable fonts and space colours
- **English and German**, switchable at the top right
- Saves automatically, with undo. A story is a single `.story` file on your computer; the app does not go online.

## Install

1. Download `Storyboard-windows.zip` from the [latest release](https://github.com/Ed1eee/Storyboard/releases/latest).
2. Unzip the whole folder and start `Storyboard.exe`.

The app is not signed, so Windows may show a warning the first time you start it.

## First steps

| Action | How |
| --- | --- |
| Add a scene, character or chapter | Double-click empty space |
| Connect two cards | Drag from the glowing dot of one card to the other |
| Add pictures | Drop them on a card |
| Format text | Select it |
| Move a card into a chapter | Drag it onto the chapter, or right-click it |
| Open a chapter | Double-click it |
| Move and zoom | Drag empty space, turn the mouse wheel |

## Feedback

English or German, both are welcome. You need a free GitHub account.

- **Feature request or bug:** [open an issue](https://github.com/Ed1eee/Storyboard/issues/new)
- **Comments, critique and questions:** [write in the discussions](https://github.com/Ed1eee/Storyboard/discussions)

## Build from source

Needs Windows and Python 3.13. In PowerShell:

```powershell
cd src
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python storyboard.py
```

Run the tests and build the app into `dist\Storyboard`:

```powershell
.venv\Scripts\python -m unittest
.venv\Scripts\pyinstaller --noconfirm Storyboard.spec
```

| File | Content |
| --- | --- |
| `storyboard.py` | Window, map and cards |
| `story.py` | Story data and the `.story` file format (SQLite) |
| `language.py` | English texts; the German ones are in the code |

## Licences

Storyboard itself currently has no licence: you may look at the code here, but all rights are reserved.

The download contains [Qt for Python](https://doc.qt.io/qtforpython-6/) (PySide6, LGPLv3) and [Python](https://docs.python.org/3/license.html) (PSF License). Their licence texts are in the `licenses` folder of the download.
