"""Storyboard: plan a game story as a star map of scenes and characters."""
import math
import random
import sqlite3
import sys
import time
import uuid
import zlib
from collections import Counter
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from PySide6.QtCore import (QBuffer, QPointF, QRectF, QLibraryInfo, QLocale, QSettings, QSize, QStandardPaths, Qt, QThreadPool, QTimer,
                            QTranslator, Signal)
from PySide6.QtGui import (QAbstractTextDocumentLayout, QColor, QFont, QFontMetricsF, QGuiApplication, QIcon, QImage, QImageReader, QKeySequence, QPainter,
                           QPainterPath, QPalette, QPen, QPixmap, QPolygonF, QRadialGradient, QSyntaxHighlighter, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextOption, QTransform)
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog,
                               QFontComboBox, QFormLayout, QFrame, QGridLayout, QGraphicsItem, QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsPolygonItem,
                               QGraphicsScene, QGraphicsTextItem, QGraphicsView, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
                               QPushButton, QSpinBox, QStyle, QTabWidget, QVBoxLayout, QWidget)

import language
from language import tr
from story import CAST, Card, Names, NotAStory, Story, import_json, styles_to_text, text_to_styles

SPACE, PANEL, EDGE = QColor('#070a14'), QColor('#121a2d'), QColor('#2c3a5c')
TEXT, SOFT, SUN = QColor('#e8eef9'), QColor('#94a3c4'), QColor('#ffb45c')
ORBITS = [QColor(c) for c in ('#74d3ff', '#ff8f7d', '#8fe6a9', '#c6a6ff', '#ff9bd0', '#7fe3d8')]  # one colour per character
LABEL, BODY = ['Bahnschrift', 'Segoe UI'], ['Segoe UI']
MENTION = QColor('#c08bff')
PORTAL = QColor('#86b4ff')  # chapters
ALIGN = {'left': Qt.AlignmentFlag.AlignLeft, 'center': Qt.AlignmentFlag.AlignHCenter, 'right': Qt.AlignmentFlag.AlignRight}
STANDARD = {'szene': 280, 'figur': 190, 'kapitel': 320}  # card widths, everything else follows from them
LIMITS = {'szene': (200, 1000), 'figur': (150, 800), 'kapitel': (240, 1000)}
PROMPTS = {'szene': ('Titel der Szene', 'Was passiert hier?'), 'figur': ('Name der Figur', 'Wer ist das?'), 'kapitel': ('Titel des Kapitels', 'Worum geht es?')}
TILE = 38
FONT_SIZES = 8, 72
TINY = .33  # below this zoom cards show shapes instead of text
# Pixmaps are prepared at twice the size they are drawn, for zooming in and high-dpi screens.
# Pictures keep their shape and only have to fit in here; just the tiny round faces are cropped.
SIZES = {'picture': QSize(640, 640), 'picture large': QSize(1280, 1280), 'thumb': QSize(76, 76), 'face': QSize(68, 68)}
TALLEST = 1.5  # very tall pictures get narrower instead of making the card endless
IMAGE_FILTER = ' (*.png *.jpg *.jpeg *.webp *.gif *.bmp *.svg *.tif *.tiff)'
HINTS = {
    'port': 'Auf eine andere Karte ziehen: verbinden\nIns Leere ziehen: neue Szene', 'del': 'Karte löschen (Entf)',
    'pic': 'Klicken: Bilder hinzufügen (B)', 'add': 'Weitere Bilder hinzufügen (B)', 'thumb': 'Dieses Bild groß zeigen',
    'open': 'Kapitel öffnen', 'cut': 'Bild entfernen', 'corner': 'Ziehen: Größe ändern', 'body': '',
}


def font(families, pixels, weight=QFont.Weight.Normal):
    f = QFont(families)
    f.setPixelSize(pixels)
    f.setWeight(weight)
    return f


def orbit_color(card_id):
    return ORBITS[zlib.crc32(card_id.encode()) % len(ORBITS)]


@dataclass(frozen=True)
class Look:
    """How texts on the cards and space look. Belongs to the user, not to a story."""
    title_font: str = 'Bahnschrift'
    title_size: int = 18
    title_bold: bool = True
    title_color: str = '#e8eef9'
    text_font: str = 'Segoe UI'
    text_size: int = 13
    text_bold: bool = False
    text_color: str = '#e8eef9'
    name_color: str = '#c08bff'
    space_color: str = '#070a14'
    glow1_color: str = '#1b3a6b'
    glow2_color: str = '#4a2350'
    glow3_color: str = '#123f4d'
    star_color: str = '#dce4f7'

    def font(self, field):
        weight = QFont.Weight.DemiBold if getattr(self, f'{field}_bold') else QFont.Weight.Normal
        return font([getattr(self, f'{field}_font'), 'Segoe UI'], getattr(self, f'{field}_size'), weight)

    @classmethod
    def load(cls):
        """Reads the settings; anything missing or damaged falls back to the standard."""
        settings, values = QSettings(), {}
        for name, standard in asdict(cls()).items():
            value = settings.value(f'look/{name}')
            if isinstance(standard, bool):
                values[name] = str(value).lower() == 'true' if value is not None else standard
            elif isinstance(standard, int):
                low, high = FONT_SIZES
                values[name] = min(high, max(low, int(value))) if str(value).isdecimal() else standard
            elif name.endswith('_color'):
                values[name] = value if QColor.isValidColorName(str(value)) else standard
            else:
                values[name] = value or standard
        return cls(**values)

    def save(self):
        for name, value in asdict(self).items():
            QSettings().setValue(f'look/{name}', value)


# ---------------------------------------------------------------- images

def decode(data):
    # QImage.fromData would block the UI thread while decoding, QImageReader does not.
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QBuffer.OpenModeFlag.ReadOnly)
    return QImageReader(buffer).read()


def picture_ratio(data):
    """Width / height, read from the first bytes without decoding the picture."""
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QBuffer.OpenModeFlag.ReadOnly)
    size = QImageReader(buffer).size()
    return size.width() / size.height() if size.isValid() and size.height() else None


def prepare(image, kind):
    """Scales a picture for display and rounds its corners. Nothing is cut off, except for the round faces."""
    if image.isNull():
        return None
    face = kind == 'face'
    mode = Qt.AspectRatioMode.KeepAspectRatioByExpanding if face else Qt.AspectRatioMode.KeepAspectRatio
    size = image.size().scaled(SIZES[kind], mode).expandedTo(QSize(1, 1))
    scaled = image.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    out = QImage(SIZES[kind] if face else size, QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(0)
    shape = QPainterPath()
    rect, corner = QRectF(out.rect()), max(size.width(), size.height()) / (12 if kind == 'thumb' else 60)
    shape.addEllipse(rect) if face else shape.addRoundedRect(rect, corner, corner)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setClipPath(shape)
    p.drawImage(QPointF((out.width() - size.width()) / 2, 0), scaled)
    p.end()
    return out


def import_picture(path):
    # shortcut: pictures shrink to 1280 px so stories load fast, raise it if you need the originals inside the file
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        return None
    if max(image.width(), image.height()) > 1280:
        image = image.scaled(1280, 1280, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    return bytes(buffer.data()) if image.save(buffer, 'WEBP', 88) else None


# ---------------------------------------------------------------- items on the map

def style_of(char_format):
    """What was set by hand on a piece of text, without the standard look."""
    has, kinds, style = char_format.hasProperty, QTextCharFormat.Property, {}
    if has(kinds.FontFamilies):
        style['font'] = char_format.fontFamilies()[0]
    if has(kinds.FontPixelSize):
        style['size'] = char_format.intProperty(kinds.FontPixelSize)
    if has(kinds.FontWeight):
        style['bold'] = char_format.fontWeight() >= QFont.Weight.DemiBold
    if has(kinds.FontItalic):
        style['italic'] = char_format.fontItalic()
    if has(kinds.TextUnderlineStyle):
        style['underline'] = char_format.fontUnderline()
    if has(kinds.ForegroundBrush):
        style['color'] = char_format.foreground().color().name()
    return style


def format_for(style):
    out = QTextCharFormat()
    if style.get('font'):
        out.setFontFamilies([style['font']])
    if 'size' in style:
        low, high = FONT_SIZES
        out.setProperty(QTextCharFormat.Property.FontPixelSize, min(high, max(low, style['size'])))
    if 'bold' in style:
        out.setFontWeight(QFont.Weight.Bold if style['bold'] else QFont.Weight.Normal)
    if 'italic' in style:
        out.setFontItalic(style['italic'])
    if 'underline' in style:
        out.setFontUnderline(style['underline'])
    if QColor.isValidColorName(style.get('color', '')):
        out.setForeground(QColor(style['color']))
    return out


def aligned(alignment):
    out = QTextBlockFormat()
    out.setAlignment(alignment)
    return out


def block_align(block):
    """'left', 'center' or 'right' if chosen by hand, else None."""
    block_format = block.blockFormat()
    if block_format.hasProperty(QTextBlockFormat.Property.BlockAlignment):
        return next((name for name, flag in ALIGN.items() if block_format.alignment() & flag), None)


def fragments(block):
    """The differently formatted pieces of a paragraph."""
    step = block.begin()
    while not step.atEnd():
        yield step.fragment()
        step += 1


class Marks(QSyntaxHighlighter):
    """Makes the names of characters stand out while you type."""

    def __init__(self, field):
        super().__init__(field.document())
        self.field = field
        self.look = QTextCharFormat()
        self.look.setFontWeight(QFont.Weight.Bold)
        self.look.setFontUnderline(True)

    def highlightBlock(self, text):
        for start, length, _ in self.field.owner.names_in(text):
            look, place = QTextCharFormat(self.look), self.currentBlock().position() + start
            if any(f.contains(place) and 'color' in style_of(f.charFormat()) for f in fragments(self.currentBlock())):
                look.clearForeground()  # a colour chosen by hand wins
            self.setFormat(start, length, look)


class Field(QGraphicsTextItem):
    """Title or text, edited right on the card."""

    def __init__(self, card_item, name, hint, width, align):
        super().__init__(card_item)
        self.owner, self.name, self.hint = card_item, name, hint
        self.setTextWidth(width)
        self.document().setDefaultTextOption(QTextOption(align))
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setAcceptDrops(False)
        self.document().contentsChanged.connect(self.changed)
        self.syncing = False
        self.marks = Marks(self)
        self.show_look()

    def show_look(self):
        look = self.owner.window.look
        self.syncing = True
        self.setFont(look.font(self.name))
        self.setDefaultTextColor(QColor(getattr(look, f'{self.name}_color')))
        self.marks.look.setForeground(QColor(look.name_color))
        self.syncing = False

    def mark_names(self):
        self.syncing = True
        self.marks.rehighlight()
        self.syncing = False

    def name_at(self, pos):
        """Id of the character whose name is at this spot."""
        place = self.document().documentLayout().hitTest(pos, Qt.HitTestAccuracy.ExactHit)
        if place < 0:
            return None
        block = self.document().findBlock(place)
        place -= block.position()
        return next((card_id for start, length, card_id in self.owner.names_in(block.text()) if start <= place <= start + length), None)

    def hoverMoveEvent(self, event):
        name = self.name_at(event.pos())
        self.setCursor(Qt.CursorShape.PointingHandCursor if name else Qt.CursorShape.IBeamCursor)
        self.setToolTip(tr('Klicken: Figur daneben öffnen') if name else '')

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self.textCursor().hasSelection():
            self.owner.window.format_menu.open(self, event.screenPos())
        way = event.screenPos() - event.buttonDownScreenPos(Qt.MouseButton.LeftButton)
        if event.button() == Qt.MouseButton.LeftButton and way.manhattanLength() < 5 and not self.textCursor().hasSelection():
            name = self.name_at(event.pos())
            if name:
                window, beside = self.owner.window, self.owner.mapRectToScene(self.owner.panel)
                y = event.scenePos().y()
                QTimer.singleShot(0, lambda: window.open_peek(name, beside, y))

    def show_value(self, value, style):
        if self.toPlainText() != value or self.style() != style:
            self.syncing = True
            document = self.document()
            document.setUndoRedoEnabled(False)  # Ctrl+Z in the field must not undo the loading
            self.setPlainText(value)
            cursor = QTextCursor(document)
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.setCharFormat(QTextCharFormat())
            cursor.setBlockFormat(QTextBlockFormat())
            last = document.characterCount() - 1
            for start, length, run in text_to_styles(style):
                align = ALIGN.get(run.get('align'))
                cursor.setPosition(min(start, last))
                cursor.setPosition(min(start + length - bool(align), last), QTextCursor.MoveMode.KeepAnchor)  # not into the next line
                cursor.setBlockFormat(aligned(align)) if align else cursor.setCharFormat(format_for(run))
            document.setUndoRedoEnabled(True)
            self.syncing = False

    def style(self):
        """The formatted passages in the form the card stores them."""
        runs, lines, block = [], [], self.document().begin()
        while block.isValid():
            runs += [(f.position(), f.length(), style_of(f.charFormat())) for f in fragments(block)]
            align = block_align(block)
            lines.append((block.position(), block.length(), {'align': align} if align else {}))
            block = block.next()
        return styles_to_text(runs + lines)

    def selected_style(self):
        """How the first selected character looks, standard look included."""
        cursor, look = self.textCursor(), self.owner.window.look
        first = QTextCursor(self.document())
        first.setPosition(cursor.selectionStart() + 1)
        standard = {'italic': False, 'underline': False, **{k: getattr(look, f'{self.name}_{k}') for k in ('font', 'size', 'bold', 'color')}}
        align = block_align(self.document().findBlock(cursor.selectionStart())) or ('left' if self.owner.scene_card else 'center')
        return {**standard, **style_of(first.charFormat()), 'align': align}

    def format_selection(self, style):
        """Applies the given properties to the selected text; None removes everything set by hand."""
        self.owner.window.editing = None  # an undo step of its own
        cursor = self.textCursor()
        cursor.beginEditBlock()
        if style is None:
            cursor.setCharFormat(QTextCharFormat())
            cursor.setBlockFormat(QTextBlockFormat())
        elif 'align' in style:
            cursor.setBlockFormat(aligned(ALIGN[style['align']]))  # whole lines, however little is selected
        else:
            cursor.mergeCharFormat(format_for(style))
        cursor.endEditBlock()
        self.owner.window.editing = None

    def changed(self):
        if not self.syncing:
            self.owner.layout()
            text, style, card = self.toPlainText(), self.style(), self.owner.card
            if (text, style) != (getattr(card, self.name), getattr(card, f'{self.name}_style')):  # marking names also ends up here
                self.owner.window.edit(card.id, self.name, text, style)

    def paint(self, p, option, widget=None):
        if p.worldTransform().m11() < TINY:  # unreadable anyway, and text is what makes zooming slow
            if not self.document().isEmpty():
                bar = self.boundingRect().adjusted(6, 9, -6, 0)
                bar.setHeight(8 if self.name == 'title' else 5)
                p.fillRect(bar, self.defaultTextColor() if self.name == 'title' else EDGE)
            return
        if not self.hasFocus() and not self.owner.window.format_menu.serves(self):  # Qt can leave a text cursor behind in fields that lost the focus
            context = QAbstractTextDocumentLayout.PaintContext()
            context.palette.setColor(QPalette.ColorRole.Text, self.defaultTextColor())
            self.document().documentLayout().draw(p, context)
            self.paint_hint(p)
            return
        option.state &= ~(QStyle.StateFlag.State_HasFocus | QStyle.StateFlag.State_Selected)
        super().paint(p, option, widget)
        self.paint_hint(p)

    def paint_hint(self, p):
        if self.document().isEmpty():
            p.setPen(SOFT)
            p.setFont(self.font())
            p.drawText(self.boundingRect().adjusted(4, 4, -4, -4), self.document().defaultTextOption().alignment() | Qt.AlignmentFlag.AlignTop, tr(self.hint))

    def focusInEvent(self, event):
        self.owner.window.editing = None
        self.owner.window.raise_item(self.owner)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        # Lists and the colour picker of the format menu take the focus for a moment, the selection has to survive that.
        if event.reason() not in (Qt.FocusReason.PopupFocusReason, Qt.FocusReason.ActiveWindowFocusReason):
            self.owner.window.format_menu.hide()
            cursor = self.textCursor()
            if cursor.hasSelection():
                cursor.clearSelection()
                self.setTextCursor(cursor)
        super().focusOutEvent(event)
        self.update()

    def keyPressEvent(self, event):
        menu, toggle = self.owner.window.format_menu, None
        if event.modifiers() == Qt.KeyboardModifier.ControlModifier and self.textCursor().hasSelection():
            toggle = {Qt.Key.Key_B: 'bold', Qt.Key.Key_I: 'italic', Qt.Key.Key_U: 'underline'}.get(event.key())
        if toggle:
            self.format_selection({toggle: not self.selected_style()[toggle]})
            menu.show_state()
        elif event.key() == Qt.Key.Key_Escape and menu.serves(self):
            menu.hide()
        elif event.key() == Qt.Key.Key_Escape:
            if not self.owner.window.close_peek():
                self.owner.setFocus()
        elif self.name == 'title' and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.owner.text.setFocus()
        elif event.matches(QKeySequence.StandardKey.Paste):  # plain text only, no foreign formatting
            text = QGuiApplication.clipboard().text()
            self.textCursor().insertText(' '.join(text.split()) if self.name == 'title' else text)
        else:
            super().keyPressEvent(event)
        if menu.serves(self) and not self.textCursor().hasSelection():
            menu.hide()

    def contextMenuEvent(self, event):
        if self.textCursor().hasSelection():
            self.owner.window.format_menu.open(self, event.screenPos())
        else:
            self.owner.contextMenuEvent(event)


class CardItem(QGraphicsItem):
    """A card on the map. As a peek it is a second view of a character next to a text that mentions it."""

    def __init__(self, window, card, peek=False):
        super().__init__()
        self.window, self.card, self.cast, self.peek = window, card, [], peek
        self.scene_card = card.kind != 'figur'  # a panel with the picture on top, not a planet
        self.is_chapter = card.kind == 'kapitel'
        self.width = STANDARD[card.kind]
        self.color = PORTAL if self.is_chapter else SUN if self.scene_card else orbit_color(card.id)
        align = Qt.AlignmentFlag.AlignLeft if self.scene_card else Qt.AlignmentFlag.AlignHCenter
        self.title = Field(self, 'title', PROMPTS[card.kind][0], self.width - 16, align)
        self.text = Field(self, 'text', PROMPTS[card.kind][1], self.width - 16, align)
        self.panel = self.pic = self.del_rect = self.add_rect = self.open_rect = QRectF()
        self.origin = ''
        self.port = QPointF()
        self.press = None
        self.target = self.hovered = False
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable)
        self.setAcceptHoverEvents(True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.setZValue(1)
        self.show_card(card)

    # ---- content ----
    def show_card(self, card):
        self.card = card
        self.width = card.width or STANDARD[card.kind]
        if not self.peek:
            self.setPos(card.x, card.y)
        self.title.show_value(card.title, card.title_style)
        self.text.show_value(card.text, card.text_style)
        self.layout()

    def show_cast(self, cast):
        if cast != self.cast:
            self.cast = cast
            self.layout()

    @property
    def fixed(self):
        """Among all characters the cards stand in rows and cannot be moved."""
        return self.window.chapter == CAST and not self.peek

    def names_in(self, text):
        return self.window.names.find(text, skip=self.card.id)

    def layout(self):
        self.prepareGeometryChange()
        w = self.width
        room = w - 20 if self.scene_card else w - 50
        ratio = self.window.story.ratios.get(self.card.image) or (260 / 146 if self.scene_card else 1)
        height = min(room / ratio, room * TALLEST)
        self.pic = QRectF((w - height * ratio) / 2, 30 if self.scene_card else 0, height * ratio, height)
        self.steep = height / room
        top = 0 if self.scene_card else height / 2
        self.del_rect = QRectF(w - 30, 2 if self.scene_card else top + 18, 28, 26)
        y = self.pic.bottom() + 8
        self.tiles, self.add_rect = [], QRectF()
        if self.card.images or self.is_chapter:
            per_row = int((w - 16) // (TILE + 6))
            spots = []
            for i in range(len(self.card.images) + 1):
                row, column = divmod(i, per_row)
                in_row = min(per_row, len(self.card.images) + 1 - row * per_row)
                left = 10 if self.scene_card else (w - in_row * (TILE + 6) + 6) / 2
                spots.append(QRectF(left + column * (TILE + 6), y + 2 + row * (TILE + 6), TILE, TILE))
            self.add_rect = spots.pop()
            self.tiles = list(zip(spots, self.card.images))
            y = self.add_rect.bottom() + 6
        for field in (self.title, self.text):
            if field.textWidth() != w - 16:
                field.setTextWidth(w - 16)
        self.title.setPos(8, y)
        self.text.setPos(8, self.title.y() + self.title.boundingRect().height() - 4)
        bottom = self.text.y() + max(44, self.text.boundingRect().height()) + 4
        self.chips = []
        if self.cast:
            metrics, x, y = QFontMetricsF(self.chip_font()), 12, bottom + 8
            for figure in self.cast:
                name = metrics.elidedText(figure.title or tr('Ohne Namen'), Qt.TextElideMode.ElideRight, w - 70)
                width = 34 + 6 + metrics.horizontalAdvance(name)
                if x > 12 and x + width > w - 12:
                    x, y = 12, y + 40
                self.chips.append((QRectF(x, y, 34, 34), name, figure))
                x += width + 12
            bottom = y + 42
        self.divider = self.chips[0][0].top() - 8 if self.chips else None
        if self.is_chapter:
            self.open_rect = QRectF(10, bottom + 2, w - 20, 34)
            bottom += 46
        self.origin = ''
        if (self.peek or self.fixed) and self.card.chapter != self.window.chapter:
            self.origin = tr('Aus: {place}', place=self.window.place_name(self.card.chapter))
            bottom += 24
        self.panel = QRectF(0, top, w, bottom - top)
        self.port = QPointF(w, self.panel.center().y()) if self.scene_card else QPointF(self.pic.right() + 5, top)
        self.update()
        if not self.peek:
            self.window.route_links(self.card.id)

    def chip_font(self):
        look = self.window.look
        return font([look.title_font, 'Segoe UI'], min(look.text_size, 24))  # more does not fit next to a face

    def anchor(self):
        """The shape links attach to: the whole scene, or just a character's planet."""
        return (self.panel if self.scene_card else self.pic.adjusted(-6, -6, 6, 6)).translated(self.pos())

    def corners(self):
        """(corner point, x direction, y direction) for all four corners; a character's include its planet."""
        r = QRectF(0, 0, self.width, self.panel.bottom())
        return ((r.topLeft(), -1, -1), (r.topRight(), 1, -1), (r.bottomLeft(), -1, 1), (r.bottomRight(), 1, 1))

    def boundingRect(self):
        return QRectF(-16, -16, self.width + 32, self.panel.bottom() + 32)

    def shape(self):
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        path.addRect(self.panel)
        if not self.scene_card:
            path.addRect(self.pic) if self.card.image else path.addEllipse(self.pic)
        if not self.peek:
            path.addEllipse(self.port, 16, 16)
            for point, _, _ in self.corners():
                path.addRect(point.x() - 9, point.y() - 9, 18, 18)
        return path

    def paint(self, p, option, widget=None):
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        tiny = p.worldTransform().m11() < TINY
        lit = self.target or self.hasFocus() or self.window.link_from == self.card.id
        p.setPen(QPen(MENTION, 2) if self.peek else QPen(self.color, 3) if lit else QPen(EDGE, 1.2))
        p.setBrush(PANEL)
        p.drawRoundedRect(self.panel, 8, 8)
        if (self.hovered or lit) and not self.peek and not tiny:
            p.setPen(QPen(self.color, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for c, sx, sy in self.corners():
                p.drawPolyline([c + QPointF(-14 * sx, 0), c, c + QPointF(0, -14 * sy)])

        if not self.scene_card:
            p.setPen(QPen(self.color, 2))
            p.setBrush(SPACE)
            frame = self.pic.adjusted(-5, -5, 5, 5)
            p.drawRoundedRect(frame, 9, 9) if self.card.image else p.drawEllipse(frame)
        picture = self.window.picture(self.card.image, 'picture', large=max(self.pic.width(), self.pic.height()) > 400)
        if picture:
            p.drawPixmap(self.pic, picture, QRectF(picture.rect()))
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor('#1b2742'))
            p.drawRoundedRect(self.pic, 5, 5) if self.scene_card or self.card.image else p.drawEllipse(self.pic)
            if self.is_chapter and not self.card.image:
                self.paint_contents(p)
            elif not self.card.image or picture is not None:
                p.setPen(SOFT)
                p.setFont(font(BODY, 13))
                p.drawText(self.pic.adjusted(12, 0, -12, 0), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, tr('Bild nicht lesbar' if self.card.image else 'Bilder wählen oder hierher ziehen'))
        self.paint_tiles(p, tiny)

        p.setPen(SOFT)
        p.setFont(font(LABEL, 13))
        if self.scene_card and not tiny:
            p.drawText(QRectF(12, 0, self.width - 50, 30), Qt.AlignmentFlag.AlignVCenter,
                       tr('Kapitel · Karten: {count}', count=len(self.window.story.inside(self.card.id))) if self.is_chapter else tr('Szene'))
        p.setPen(QPen(SOFT, 1.6))
        paint_x(p, self.del_rect.center(), 4)

        if self.chips:
            p.setPen(QPen(EDGE, 1))
            p.drawLine(QPointF(12, self.divider), QPointF(self.width - 12, self.divider))
        for rect, name, figure in self.chips:
            face = self.window.picture(figure.image, 'face')
            p.setPen(QPen(orbit_color(figure.id), 2))
            p.setBrush(SPACE)
            p.drawEllipse(rect)
            if face:
                p.drawPixmap(rect.adjusted(2, 2, -2, -2), face, QRectF(face.rect()))
            if tiny:
                continue
            p.setPen(QColor(self.window.look.text_color))
            p.setFont(self.chip_font())
            if not face:
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, name[0])
            p.drawText(QRectF(rect.right() + 6, rect.top(), self.width, rect.height()), Qt.AlignmentFlag.AlignVCenter, name)

        if self.is_chapter:
            p.setPen(QPen(self.color, 1.4))
            p.setBrush(QColor('#1a2a4d'))
            p.drawRoundedRect(self.open_rect, 5, 5)
            if not tiny:
                p.setPen(TEXT)
                p.setFont(font(LABEL, 14))
                p.drawText(self.open_rect, Qt.AlignmentFlag.AlignCenter, tr('Kapitel öffnen'))
        if self.origin:
            p.setPen(SOFT)
            p.setFont(font(LABEL, 13))
            line = QRectF(12, self.panel.bottom() - 28, self.width - 24, 22)
            p.drawText(line, Qt.AlignmentFlag.AlignCenter, QFontMetricsF(p.font()).elidedText(self.origin, Qt.TextElideMode.ElideRight, line.width()))

        if not self.peek:
            p.setPen(QPen(SPACE, 3))
            p.setBrush(self.color)
            p.drawEllipse(self.port, 9, 9)

    def paint_contents(self, p):
        """A small map of the chapter, laid out just as the chapter appears once the camera has flown in."""
        ratios, story, view = self.window.story.ratios, self.window.story, self.window.map.viewport().rect()
        boxes = {c.id: (c, rough_box(c, ratios)) for c in story.inside(self.card.id)}
        if not boxes:
            p.setPen(SOFT)
            p.setFont(font(BODY, 13))
            p.drawText(self.pic, Qt.AlignmentFlag.AlignCenter, tr('Noch leer'))
            return
        area = QRectF()
        for _, box in boxes.values():
            area |= box
        center, zoom = self.window.map.framing(area)
        scale = min(self.pic.width() / view.width(), self.pic.height() / view.height()) * zoom
        p.save()
        p.setClipRect(self.pic)
        p.translate(self.pic.center())
        p.scale(scale, scale)
        p.translate(-center)
        for a, b in story.links:
            if a in boxes and b in boxes:
                p.setPen(QPen(SOFT, 5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(curve(boxes[a][1], boxes[b][1])[0])
        for card, box in boxes.values():
            p.setPen(QPen(SUN if card.kind == 'szene' else orbit_color(card.id), 4))
            p.setBrush(PANEL)
            p.drawRoundedRect(box, 10, 10)
            thumb = self.window.picture(card.image, 'thumb')
            if thumb:
                size = QRectF(thumb.rect()).size().scaled(box.width() - 20, box.height() - 130, Qt.AspectRatioMode.KeepAspectRatio)
                p.drawPixmap(QRectF(QPointF(box.center().x() - size.width() / 2, box.top() + 12), size), thumb, QRectF(thumb.rect()))
        p.restore()

    def paint_tiles(self, p, tiny):
        for rect, image_id in self.tiles:
            thumb = self.window.picture(image_id, 'thumb')
            if thumb:
                size = QRectF(thumb.rect()).size().scaled(rect.size(), Qt.AspectRatioMode.KeepAspectRatio)
                spot = QRectF(QPointF(), size)
                spot.moveCenter(rect.center())
                p.drawPixmap(spot, thumb, QRectF(thumb.rect()))
            shown = image_id == self.card.image
            p.setPen(QPen(self.color, 2) if shown else QPen(EDGE, 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect, 5, 5)
            if shown and not tiny:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(SPACE)
                p.drawEllipse(rect.topRight(), 8, 8)
                p.setPen(QPen(TEXT, 1.6))
                paint_x(p, rect.topRight(), 3)
        if not self.add_rect.isNull() and not tiny:
            p.setPen(QPen(SOFT, 1.2, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(self.add_rect, 5, 5)
            p.setPen(QPen(SOFT, 1.8))
            c = self.add_rect.center()
            p.drawLine(c - QPointF(6, 0), c + QPointF(6, 0))
            p.drawLine(c - QPointF(0, 6), c + QPointF(0, 6))

    # ---- mouse and keyboard ----
    def part(self, pos):
        """What is at this spot: (name, detail)."""
        def near(point, reach):
            return math.hypot(pos.x() - point.x(), pos.y() - point.y()) <= reach

        if not self.peek:
            if near(self.port, 16):
                return 'port', None
            for point, sx, sy in self.corners():
                if abs(pos.x() - point.x()) <= 9 and abs(pos.y() - point.y()) <= 9:
                    return 'corner', (sx, sy)
        if self.del_rect.contains(pos):
            return 'del', None
        for rect, image_id in self.tiles:
            if image_id == self.card.image and near(rect.topRight(), 9):
                return 'cut', image_id
        for rect, image_id in self.tiles:
            if rect.contains(pos):
                return 'thumb', image_id
        if self.add_rect.contains(pos):
            return 'add', None
        if self.open_rect.contains(pos):
            return 'open', None
        return ('pic' if self.pic.contains(pos) and not self.card.images and not self.is_chapter else 'body'), None

    def hoverMoveEvent(self, event):
        part, detail = self.part(event.pos())
        shapes = Qt.CursorShape
        if part == 'corner':
            self.setCursor(shapes.SizeFDiagCursor if detail[0] == detail[1] else shapes.SizeBDiagCursor)
        else:
            self.setCursor({'port': shapes.CrossCursor, 'body': shapes.ArrowCursor if self.fixed else shapes.OpenHandCursor}.get(part, shapes.PointingHandCursor))
        hint = 'Schließen (Esc)' if self.peek and part == 'del' else HINTS[part]
        self.setToolTip(hint and tr(hint))

    def hoverEnterEvent(self, event):
        self.hovered = True
        self.update()

    def hoverLeaveEvent(self, event):
        self.hovered = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        self.window.raise_item(self)
        self.setFocus()
        self.press = (self.part(event.pos()), self.pos(), self.width, self.panel.bottom())
        self.moved = False

    def mouseMoveEvent(self, event):
        if not self.press or self.press[0][0] in ('del', 'cut'):
            return
        if not self.moved and (event.screenPos() - event.buttonDownScreenPos(Qt.MouseButton.LeftButton)).manhattanLength() < 5:
            return
        self.moved = True
        way = event.scenePos() - event.buttonDownScenePos(Qt.MouseButton.LeftButton)
        if self.press[0][0] == 'port':
            self.window.drag_link(self, event.scenePos())
        elif self.press[0][0] == 'corner':
            self.resize(way)
        elif not self.fixed:
            self.setPos(self.press[1] + way)
            if not self.peek:
                self.window.route_links(self.card.id)
                self.window.set_target(self.chapter_under(event.scenePos()))

    def chapter_under(self, pos):
        """The chapter this card would be dropped into."""
        under = None if self.is_chapter else self.window.card_at(pos, skip=self)
        return under if under and under.is_chapter else None

    def mouseDoubleClickEvent(self, event):
        if self.is_chapter and event.button() == Qt.MouseButton.LeftButton and self.part(event.pos())[0] == 'body':
            QTimer.singleShot(0, lambda: self.act('open'))
        else:
            self.mousePressEvent(event)

    def contextMenuEvent(self, event):
        if not self.peek:
            self.window.ask_where(self.card, event.screenPos())

    def resize(self, way):
        """Follows the dragged corner while the opposite one stays where it is."""
        (_, (sx, sy)), pos, width, bottom = self.press
        steep = self.steep  # how much the picture grows in height per width
        low, high = LIMITS[self.card.kind]
        self.width = round(min(high, max(low, width + (sx * way.x() + steep * sy * way.y()) / (1 + steep * steep))))
        self.layout()
        self.setPos(pos.x() + (width - self.width if sx < 0 else 0), pos.y() + (bottom - self.panel.bottom() if sy < 0 else 0))
        self.window.route_links(self.card.id)

    def mouseReleaseEvent(self, event):
        if not self.press:
            return
        (part, detail), self.press = self.press[0], None
        # Deferred: these may delete this item or open a dialog, which must not happen inside its own event.
        if self.moved and part == 'port':
            end = event.scenePos()
            QTimer.singleShot(0, lambda: self.window.drop_link(self.card.id, end))
        elif self.moved and not self.peek and part != 'corner' and self.chapter_under(event.scenePos()):
            chapter = self.chapter_under(event.scenePos()).card.id
            QTimer.singleShot(0, lambda: self.window.move_into(self.card.id, chapter))
        elif self.moved and not self.peek and (part == 'corner' or not self.fixed):
            self.window.move_card(self.card.id, self.pos(), self.width if part == 'corner' else None)
        elif not self.moved and self.part(event.pos()) == (part, detail):
            QTimer.singleShot(0, lambda: self.act(part, detail))

    def act(self, part, detail=None):
        if self.card.id not in self.window.story.cards:
            return
        if part == 'port':
            self.window.pick_link(self.card.id)
        elif part == 'del' and self.peek:
            self.window.close_peek()
        elif part == 'del':
            self.window.remove_card(self.card.id)
        elif part == 'open':
            self.window.go(self.card.id)
        elif part in ('pic', 'add'):
            self.window.choose_pictures(self.card.id)
        elif part == 'thumb':
            self.window.show_picture(self.card.id, detail)
        elif part == 'cut':
            self.window.change(lambda s: s.put(s.cards[self.card.id].without_image(detail)))

    def keyPressEvent(self, event):
        key, keys = event.key(), Qt.Key
        step = {keys.Key_Left: (-20, 0), keys.Key_Right: (20, 0), keys.Key_Up: (0, -20), keys.Key_Down: (0, 20)}.get(key)
        part = {keys.Key_Delete: 'del', keys.Key_B: 'add', keys.Key_V: 'port'}.get(key)
        if step and self.peek or part == 'port' and self.peek:
            return
        if step and step[0] and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            low, high = LIMITS[self.card.kind]
            self.window.move_card(self.card.id, self.pos(), min(high, max(low, self.width + step[0])))
        elif step and not self.fixed:
            self.window.move_card(self.card.id, self.pos() + QPointF(*step))
        elif part:
            QTimer.singleShot(0, lambda: self.act(part))
        elif key in (keys.Key_Return, keys.Key_Enter):
            self.title.setFocus()
        elif key == keys.Key_Space and self.is_chapter:
            QTimer.singleShot(0, lambda: self.act('open'))
        else:
            event.ignore()

    def focusInEvent(self, event):
        self.update()

    focusOutEvent = focusInEvent


class CutItem(QGraphicsPixmapItem):
    """The small x in the middle of a link."""

    def __init__(self, link_item, pixmap):
        super().__init__(pixmap, link_item)
        self.setOffset(-11, -11)
        self.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setShapeMode(QGraphicsPixmapItem.ShapeMode.BoundingRectShape)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tr('Verbindung lösen'))

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()

    def mouseReleaseEvent(self, event):
        window, link = self.parentItem().window, self.parentItem().link
        if self.contains(event.pos()):
            QTimer.singleShot(0, lambda: window.change(lambda s: s.disconnect(link)))


class LinkItem(QGraphicsPathItem):
    def __init__(self, window, link):
        super().__init__()
        self.window, self.link = window, link
        a, b = (window.story.cards[i] for i in link)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        figure = a if a.kind == 'figur' else b if b.kind == 'figur' else None
        if figure:
            color = QColor(orbit_color(figure.id))
            color.setAlphaF(.75)
            self.setPen(QPen(color, 2, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap))
        else:
            self.setPen(QPen(SUN, 3))
        self.arrow = None if figure else QGraphicsPolygonItem(QPolygonF([QPointF(0, 0), QPointF(-15, -8), QPointF(-15, 8)]), self)
        if self.arrow:
            self.arrow.setPen(Qt.PenStyle.NoPen)
            self.arrow.setBrush(SUN)
        self.cut = CutItem(self, window.cut_pixmap)

    def route(self):
        path, middle, end, angle = curve(self.window.items[self.link[0]].anchor(), self.window.items[self.link[1]].anchor())
        self.setPath(path)
        self.cut.setPos(middle)
        if self.arrow:
            self.arrow.setPos(end)
            self.arrow.setRotation(angle)


def rough_box(card, ratios):
    """Where a card is and about how big, without building it."""
    width, flat = card.width or STANDARD[card.kind], card.kind != 'figur'
    room = width - (20 if flat else 50)
    height = min(room / (ratios.get(card.image) or (260 / 146 if flat else 1)), room * TALLEST)
    return QRectF(card.x, card.y, width, height + 130)


def paint_x(p, center, reach):
    p.drawLine(center - QPointF(reach, reach), center + QPointF(reach, reach))
    p.drawLine(center + QPointF(-reach, reach), center + QPointF(reach, -reach))


def curve(a, b):
    """A curve between the facing edges of two rectangles: path, midpoint, end point and end direction."""
    p, q = a.center(), b.center()
    dx, dy = q.x() - p.x(), q.y() - p.y()
    if abs(dx) * (a.height() + b.height()) > abs(dy) * (a.width() + b.width()):
        side = math.copysign(1, dx)
        p.setX(p.x() + side * a.width() / 2)
        q.setX(q.x() - side * b.width() / 2)
        middle = (p + q) / 2
        c1, c2, angle = QPointF(middle.x(), p.y()), QPointF(middle.x(), q.y()), 0 if side > 0 else 180
    else:
        side = math.copysign(1, dy)
        p.setY(p.y() + side * a.height() / 2)
        q.setY(q.y() - side * b.height() / 2)
        middle = (p + q) / 2
        c1, c2, angle = QPointF(p.x(), middle.y()), QPointF(q.x(), middle.y()), 90 * side
    path = QPainterPath(p)
    path.cubicTo(c1, c2, q)
    return path, middle, q, angle


# ---------------------------------------------------------------- the map

FLIGHT, FADE = .6, .3  # seconds


class StarMap(QGraphicsView):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setScene(QGraphicsScene(-1e6, -1e6, 2e6, 2e6, self))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setAcceptDrops(True)
        self.center, self.zoom = QPointF(0, 0), 1.0
        self.goal = None  # (zoom, center) to fly to, or (zoom, cursor position) while the wheel turns
        self.trip = self.veil = None  # flight into or out of a chapter, and the old picture fading away
        self.pan = self.ask_at = None
        self.clock = QTimer(self, interval=8, timerType=Qt.TimerType.PreciseTimer)
        self.clock.timeout.connect(self.step)
        self.sky = QPixmap()
        rng = random.Random(7)
        self.stars = [(depth, size, alpha, [(rng.random(), rng.random()) for _ in range(count)])
                      for depth, size, alpha, count in ((.10, 1.6, 150, 150), (.22, 2.6, 200, 45))]

    # ---- camera ----
    def apply(self):
        self.window.format_menu.hide()
        self.setTransform(QTransform.fromScale(self.zoom, self.zoom))
        self.centerOn(self.center)
        self.viewport().update()

    def zoom_at(self, zoom, cursor):
        middle = QPointF(self.viewport().rect().center())
        fixed = self.center + (cursor - middle) / self.zoom
        self.zoom = zoom
        self.center = fixed - (cursor - middle) / zoom

    def zoom_by(self, factor, cursor=None):
        start = self.goal[0] if self.goal and self.goal[1] == 'cursor' else self.zoom
        self.fly(min(2.5, max(.08, start * factor)), 'cursor', cursor or QPointF(self.viewport().rect().center()))

    def fly(self, zoom, mode, point):
        self.goal = (zoom, mode, point)
        self.start_clock()

    def start_clock(self):
        if not self.clock.isActive():
            self.last = time.perf_counter()
            self.clock.start()

    def travel(self, center, zoom, then=None):
        """A flight that starts and ends gently and heads straight for its destination."""
        self.goal = None
        self.trip = (time.perf_counter(), self.center, self.zoom, center, zoom, then)
        self.start_clock()

    def fade_from_here(self):
        """Whatever is shown next blends in over the present picture."""
        self.veil = (self.viewport().grab(), time.perf_counter())
        self.start_clock()

    def step(self):
        now = time.perf_counter()
        k, self.last = 1 - math.exp(-14 * (now - self.last)), now
        if self.veil:
            if now - self.veil[1] >= FADE:
                self.veil = None
            self.viewport().update()
        if self.trip:
            self.step_trip(now)
        elif self.goal:
            self.step_goal(k)
        elif not self.veil:
            self.clock.stop()

    def step_trip(self, now):
        start, center0, zoom0, center1, zoom1, then = self.trip
        t = min(1, (now - start) / FLIGHT)
        e = t * t * t * (t * (6 * t - 15) + 10)
        if t == 1:
            self.trip = None
            self.look_at(center1, zoom1)
            if then:
                then()
            return
        zoom = zoom0 * (zoom1 / zoom0) ** e
        # Tied to the zoom, so one point stays put on screen and nothing swings sideways.
        share = (1 / zoom0 - 1 / zoom) / (1 / zoom0 - 1 / zoom1) if abs(math.log(zoom1 / zoom0)) > .01 else e
        self.look_at(center0 + (center1 - center0) * share, zoom)

    def step_goal(self, k):
        zoom, mode, point = self.goal
        arrived = abs(math.log(zoom / self.zoom)) < .002
        next_zoom = zoom if arrived else self.zoom * (zoom / self.zoom) ** k
        if mode == 'cursor':
            self.zoom_at(next_zoom, point)
        else:
            away = point - self.center
            arrived = arrived and math.hypot(away.x(), away.y()) * zoom < .5
            self.zoom, self.center = next_zoom, point if arrived else self.center + away * k
        if arrived:
            self.goal = None
        self.apply()

    def drawForeground(self, p, rect):
        if self.veil:
            picture, start = self.veil
            p.save()
            p.resetTransform()
            p.setOpacity(max(0, 1 - (time.perf_counter() - start) / FADE))
            p.drawPixmap(0, 0, picture)
            p.restore()

    def framing(self, area):
        """Center and zoom that show the whole area."""
        view = self.viewport().rect()
        return area.center(), max(.08, min(1, (view.width() - 60) / area.width(), (view.height() - 60) / area.height()))

    def whole(self):
        """Center and zoom that show all cards."""
        area = QRectF()
        for item in self.window.items.values():
            area |= item.sceneBoundingRect()
        return self.framing(area) if self.window.items else (QPointF(0, 0), 1)

    def into(self, item):
        """Center and zoom at which a chapter's small map turns into the chapter itself."""
        pic, view = item.mapRectToScene(item.pic), self.viewport().rect()
        return pic.center(), max(view.width() / pic.width(), view.height() / pic.height())

    def fit(self, animate=True):
        center, zoom = self.whole()
        if animate:
            self.fly(zoom, 'center', center)
        else:
            self.goal = None
            self.look_at(center, zoom)

    def look_at(self, center, zoom):
        self.center, self.zoom = center, zoom
        self.apply()

    def stop(self):
        self.goal = None

    def reveal(self, item):
        if not self.mapToScene(self.viewport().rect()).boundingRect().intersects(item.sceneBoundingRect()):
            self.fly(self.zoom, 'center', item.sceneBoundingRect().center())

    def show_whole(self, area):
        """Moves the view just as far as needed to see all of the area."""
        view = self.mapToScene(self.viewport().rect()).boundingRect()
        dx = max(0, area.right() - view.right()) or min(0, area.left() - view.left())
        dy = max(0, area.bottom() - view.bottom()) or min(0, area.top() - view.top())
        if dx or dy:
            self.fly(self.zoom, 'center', self.center + QPointF(dx, dy))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.apply()

    # ---- background ----
    def drawBackground(self, p, rect):
        p.save()
        p.resetTransform()
        size = self.viewport().size()
        if self.sky.width() < size.width() or self.sky.height() < size.height():
            self.sky = paint_sky(size.expandedTo(self.screen().size()), self.window.look)
        p.drawPixmap(0, 0, self.sky)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = size.width(), size.height()
        color = QColor(self.window.look.star_color)
        for depth, star, alpha, points in self.stars:
            color.setAlpha(alpha)
            ox, oy = self.center.x() * depth, self.center.y() * depth
            p.setPen(QPen(color, star, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPoints([QPointF((x * w - ox) % w, (y * h - oy) % h) for x, y in points])
        if not self.window.items:
            light, cast = QColor(self.window.look.space_color).lightness() > 130, self.window.chapter == CAST
            p.setPen(SPACE if light else TEXT)
            p.setFont(font(LABEL, 30, QFont.Weight.DemiBold))
            p.drawText(QRectF(0, h / 2 - 70, w, 44), Qt.AlignmentFlag.AlignCenter, tr('Noch keine Figuren') if cast else tr('Dieses Kapitel ist noch leer') if self.window.chapter else tr('Womit beginnt deine Geschichte?'))
            p.setPen(EDGE if light else SOFT)
            p.setFont(font(BODY, 15))
            p.drawText(QRectF(w / 2 - 230, h / 2 - 16, 460, 90), Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextWordWrap,
                       tr('Doppelklicke, um eine Figur anzulegen, oder zieh Charakterbilder direkt hierher.') if cast else
                       tr('Doppelklicke, um eine Szene oder Figur anzulegen, oder zieh Charakterbilder direkt hierher. Vom leuchtenden Punkt einer Karte ziehst du Verbindungen zu anderen Karten.'))
        p.restore()

    # ---- input ----
    def wheelEvent(self, event):
        if self.trip:
            return
        self.zoom_by(math.exp(event.angleDelta().y() * .0016), event.position())

    def mousePressEvent(self, event):
        if self.trip:
            return
        self.window.format_menu.hide()
        left, middle = event.button() == Qt.MouseButton.LeftButton, event.button() == Qt.MouseButton.MiddleButton
        if middle or left and self.is_empty(event.position().toPoint()):
            self.stop()
            self.scene().setFocusItem(None)
            if left:
                self.window.close_peek()
            self.pan = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.pan is None:
            super().mouseMoveEvent(event)
            return
        self.center -= (event.position() - self.pan) / self.zoom
        self.pan = event.position()
        self.apply()

    def mouseReleaseEvent(self, event):
        if self.ask_at is not None:
            pos, self.ask_at = self.ask_at, None
            self.ask_new_card(pos)
        elif self.pan is None:
            super().mouseReleaseEvent(event)
        else:
            self.pan = None
            self.viewport().unsetCursor()

    def is_empty(self, pos):
        """True between the cards; the lines themselves do not count."""
        return not any(isinstance(item, (CardItem, Field, CutItem)) for item in self.items(pos))

    def mouseDoubleClickEvent(self, event):
        if self.trip:
            return
        if event.button() == Qt.MouseButton.LeftButton and self.is_empty(event.position().toPoint()):
            self.ask_at = event.position().toPoint()  # opens on release, or that release would already pick an entry
        else:
            super().mouseDoubleClickEvent(event)

    def ask_new_card(self, pos):
        self.stop()
        spot = self.mapToScene(pos)
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        for kind, text, button in (('szene', '+ Szene', self.window.scene_button), ('figur', '+ Figur', None), ('kapitel', '+ Kapitel', self.window.chapter_button)):
            if button and not button.isEnabled():
                continue
            menu.addAction(tr(text), lambda kind=kind: self.window.add_card(kind, spot))
        menu.popup(self.viewport().mapToGlobal(pos))

    def focusInEvent(self, event):
        super().focusInEvent(event)
        menu = self.window.format_menu
        if menu.isVisible() and not menu.field.hasFocus():  # back from the colour picker: go on typing in the text
            menu.field.setFocus()

    def focusNextPrevChild(self, forward):
        """Tab walks through the cards; from a title it continues to the text."""
        focus, items = self.scene().focusItem(), list(self.window.items.values())
        if not items:
            return super().focusNextPrevChild(forward)
        if isinstance(focus, Field) and (focus.name == 'title') == forward:
            (focus.owner.text if forward else focus.owner.title).setFocus()
            return True
        owner = focus.owner if isinstance(focus, Field) else focus
        i = items.index(owner) + (1 if forward else -1) if owner in items else 0 if forward else len(items) - 1
        if not 0 <= i < len(items):
            self.scene().setFocusItem(None)
            return super().focusNextPrevChild(forward)
        items[i].setFocus()
        self.window.raise_item(items[i])
        self.reveal(items[i])
        return True

    def dragEnterEvent(self, event):
        event.setAccepted(event.mimeData().hasUrls())

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        pos = event.position().toPoint()
        event.acceptProposedAction()
        if paths:
            self.window.drop_files(paths, self.window.card_at(self.mapToScene(pos)), self.mapToScene(pos))


def paint_sky(size, look):
    sky = QPixmap(size)
    sky.fill(QColor(look.space_color))
    p = QPainter(sky)
    w, h = size.width(), size.height()
    for x, y, radius, color in ((.18, .25, .55, look.glow1_color), (.85, .75, .5, look.glow2_color), (.62, .1, .35, look.glow3_color)):
        glow = QRadialGradient(x * w, y * h, radius * w)
        inner, outer = QColor(color), QColor(color)
        inner.setAlphaF(.55)
        outer.setAlphaF(0)
        glow.setColorAt(0, inner)
        glow.setColorAt(1, outer)
        p.fillRect(sky.rect(), glow)
    rng, star = random.Random(3), QColor(look.star_color)
    for _ in range(w * h // 5000):
        star.setAlpha(rng.randint(25, 120))
        p.setPen(star)
        p.drawPoint(rng.randrange(w), rng.randrange(h))
    p.end()
    return sky


def paint_cut():
    pixmap = QPixmap(66, 66)
    pixmap.setDevicePixelRatio(3)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(EDGE, 1))
    p.setBrush(PANEL)
    p.drawEllipse(QPointF(11, 11), 9, 9)
    p.setPen(QPen(TEXT, 1.6))
    p.drawLine(QPointF(8, 8), QPointF(14, 14))
    p.drawLine(QPointF(8, 14), QPointF(14, 8))
    p.end()
    return pixmap


# ---------------------------------------------------------------- formatting selected text

def align_icon(name):
    """Four lines of text, dark on the highlighted button."""
    icon = QIcon()
    for state, color in ((QIcon.State.Off, TEXT), (QIcon.State.On, QColor('#1a1206'))):
        pixmap = QPixmap(48, 48)
        pixmap.setDevicePixelRatio(3)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        p.setPen(QPen(color, 1.6))
        for i, width in enumerate((13, 8, 13, 6)):
            x = {'left': 1.5, 'center': 8 - width / 2, 'right': 14.5 - width}[name]
            p.drawLine(QPointF(x, 3 + i * 3.4), QPointF(x + width, 3 + i * 3.4))
        p.end()
        icon.addPixmap(pixmap, QIcon.Mode.Normal, state)
    return icon


class FormatMenu(QFrame):
    """Appears at the cursor when text is selected. Never takes the focus, so typing and Ctrl+C keep working."""
    COLORS = '#e8eef9', '#ff6b6b', '#ffb45c', '#ffe066', '#8fe6a9', '#74d3ff', '#c08bff', '#ff9bd0'
    STEPS = 10, 12, 13, 14, 16, 18, 20, 24, 28, 32, 40, 48, 60, 72

    def __init__(self, view):
        super().__init__(view.viewport(), objectName='formatMenu')
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.field = None
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 8, 8, 8)
        column.setSpacing(6)

        row = QHBoxLayout()
        self.toggles = {}
        for name, letter in (('bold', 'B'), ('italic', 'I'), ('underline', 'U')):
            button = self.toggles[name] = QPushButton(letter, checkable=True)
            button.setStyleSheet({'bold': 'font-weight: 700', 'italic': 'font-style: italic', 'underline': 'text-decoration: underline'}[name])
            button.clicked.connect(lambda on, name=name: self.use({name: on}))
            row.addWidget(button)
        self.size_box = QComboBox()
        self.size_box.activated.connect(lambda i: self.use({'size': self.size_box.itemData(i)}))
        row.addWidget(self.size_box, 1)
        column.addLayout(row)

        row = QHBoxLayout()
        self.aligns = {}
        for name in ALIGN:
            button = self.aligns[name] = QPushButton(checkable=True, icon=align_icon(name))
            button.clicked.connect(lambda _, name=name: self.use({'align': name}))
            row.addWidget(button, 1)
        column.addLayout(row)

        self.font_box = QFontComboBox(editable=False)
        self.font_box.setMaximumWidth(230)
        self.font_box.activated.connect(lambda _: self.use({'font': self.font_box.currentFont().family()}))
        column.addWidget(self.font_box)

        row = QHBoxLayout()
        row.setSpacing(4)
        self.swatches = []
        for color in self.COLORS:
            button = QPushButton(clicked=lambda _=False, color=color: self.use({'color': color}))
            button.setFixedSize(22, 22)
            button.setStyleSheet(f'background: {color}; border: 1px solid #0b1020; border-radius: 11px; padding: 0;')
            button.setAccessibleName(color)
            row.addWidget(button)
            self.swatches.append(button)
        self.more = QPushButton('…', clicked=self.pick_color)
        self.more.setFixedSize(30, 22)
        self.more.setStyleSheet('padding: 0;')
        row.addWidget(self.more)
        column.addLayout(row)

        self.reset = QPushButton(clicked=lambda: self.use(None))
        column.addWidget(self.reset)
        for child in self.findChildren(QWidget):
            child.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

    def show_texts(self):
        for name, text in (('bold', 'Fett'), ('italic', 'Kursiv'), ('underline', 'Unterstrichen')):
            self.toggles[name].setToolTip(f'{tr(text)} (Ctrl+{self.toggles[name].text()})' if language.current == 'en' else f'{tr(text)} (Strg+{self.toggles[name].text()})')
            self.toggles[name].setAccessibleName(tr(text))
        for name, text in (('left', 'Linksbündig'), ('center', 'Mittig'), ('right', 'Rechtsbündig')):
            self.aligns[name].setToolTip(tr(text))
            self.aligns[name].setAccessibleName(tr(text))
        for control, text in ((self.size_box, 'Schriftgröße'), (self.font_box, 'Schriftart'), (self.more, 'Farbe wählen')):
            control.setToolTip(tr(text))
            control.setAccessibleName(tr(text))
        self.reset.setText(tr('Formatierung entfernen'))

    def serves(self, field):
        return self.field is field and self.isVisible()

    def open(self, field, screen_pos):
        self.field = field
        self.show_state()
        self.adjustSize()
        area, spot = self.parentWidget().rect(), self.parentWidget().mapFromGlobal(screen_pos)
        x = min(spot.x() + 6, area.right() - self.width() - 6)
        below = spot.y() + 18
        y = below if below + self.height() < area.bottom() else spot.y() - self.height() - 18
        self.move(max(6, x), max(6, y))
        self.show()
        self.raise_()

    def hideEvent(self, event):
        field, self.field = self.field, None
        if field:
            field.update()

    def show_state(self):
        if not self.field or not self.field.textCursor().hasSelection():
            return
        style = self.field.selected_style()
        for name, button in self.toggles.items():
            button.setChecked(style[name])
        for name, button in self.aligns.items():
            button.setChecked(name == style['align'])
        self.size_box.clear()
        for size in sorted({*self.STEPS, style['size']}):
            self.size_box.addItem(f'{size} px', size)
        self.size_box.setCurrentIndex(self.size_box.findData(style['size']))
        self.font_box.setCurrentFont(QFont(style['font']))

    def use(self, style):
        if self.field:
            self.field.format_selection(style)
            self.show_state()

    def pick_color(self):
        field = self.field
        color = QColorDialog.getColor(QColor(field.selected_style()['color']), self.window(), tr('Farbe wählen'))
        if color.isValid() and self.field is field:
            self.use({'color': color.name()})


# ---------------------------------------------------------------- window

class LookDialog(QDialog):
    """Fonts and colours of the cards and of space; every change shows on the map at once."""

    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.setWindowTitle(tr('Aussehen'))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(self)
        tabs = QTabWidget()
        column.addWidget(tabs)
        self.controls = {}
        self.page(tabs, 'Schrift')
        for field, name in (('title', 'Titel'), ('text', 'Text')):
            self.heading(name)
            family, size, bold = QFontComboBox(), QSpinBox(), QCheckBox(tr('Fett'))
            family.setEditable(False)
            size.setRange(*FONT_SIZES)
            size.setSuffix(' px')
            self.add(f'{field}_font', 'Schriftart', family, family.currentFontChanged, lambda f: f.family(), lambda c, v: c.setCurrentFont(QFont(v)))
            self.add(f'{field}_size', 'Schriftgröße', size, size.valueChanged, int, QSpinBox.setValue)
            self.add(f'{field}_bold', '', bold, bold.toggled, bool, QCheckBox.setChecked)
            self.add_color(f'{field}_color', 'Farbe')
        self.heading('Figurennamen im Text')
        self.add_color('name_color', 'Farbe')
        self.page(tabs, 'Weltraum')
        self.space = {'space_color': 'Hintergrund', 'glow1_color': 'Nebel links', 'glow2_color': 'Nebel rechts', 'glow3_color': 'Nebel oben', 'star_color': 'Sterne'}
        for name, label in self.space.items():
            self.add_color(name, label)
        row = QHBoxLayout()
        row.addWidget(QPushButton(tr('Standard wiederherstellen'), clicked=lambda: self.restore(tabs.currentIndex() == 1), autoDefault=False))
        row.addStretch()
        row.addWidget(QPushButton(tr('Fertig'), clicked=self.accept, default=True))
        column.addLayout(row)
        self.show_values()

    def page(self, tabs, name):
        page = QWidget()
        self.form = QFormLayout(page)
        self.form.setContentsMargins(14, 12, 14, 14)
        self.form.setVerticalSpacing(9)
        tabs.addTab(page, tr(name))

    def heading(self, text):
        label = QLabel(tr(text))
        label.setProperty('heading', True)
        self.form.addRow(label)

    def restore(self, space):
        """Resets the page on display and leaves the other one alone."""
        self.use(replace(self.window_.look, **{k: v for k, v in asdict(Look()).items() if (k in self.space) == space}))

    def add(self, name, label, control, changed, read, write):
        self.controls[name] = (control, write)
        control.setAccessibleName(tr(label) if label else name)
        changed.connect(lambda value: self.use(replace(self.window_.look, **{name: read(value)})))
        self.form.addRow(tr(label) if label else '', control)

    def add_color(self, name, label):
        button = QPushButton(autoDefault=False)

        def write(button, value):
            button.setText(value)
            dark = QColor(value).lightness() < 130
            button.setStyleSheet(f'background: {value}; color: {"#ffffff" if dark else "#10131c"};')

        def pick():
            color = QColorDialog.getColor(QColor(getattr(self.window_.look, name)), self, tr('Farbe wählen'))
            if color.isValid():
                self.use(replace(self.window_.look, **{name: color.name()}))
        button.clicked.connect(pick)
        self.controls[name] = (button, write)
        button.setAccessibleName(tr(label))
        self.form.addRow(tr(label), button)

    def use(self, look):
        self.window_.set_look(look)
        self.show_values()

    def show_values(self):
        for name, (control, write) in self.controls.items():
            blocked = control.blockSignals(True)
            write(control, getattr(self.window_.look, name))
            control.blockSignals(blocked)


STYLE = '''
QMainWindow, #bar { background: #0b1020; }
QPushButton { background: #18223a; color: #e8eef9; border: 1px solid #2c3a5c; border-radius: 5px; padding: 6px 12px; font: 14px Bahnschrift, "Segoe UI"; }
QPushButton:hover { background: #22304f; }
QPushButton:focus { border-color: #ffb45c; }
QPushButton:disabled { color: #5d6b8c; background: #111829; }
QPushButton[main="true"] { background: #ffb45c; border-color: #ffb45c; color: #1a1206; }
QPushButton[main="true"]:hover { background: #ffc782; }
QPushButton[main="true"]:focus { border-color: #e8eef9; }
QPushButton[main="true"]:disabled { background: #111829; border-color: #2c3a5c; color: #5d6b8c; }
QLabel { color: #94a3c4; font: 13px "Segoe UI"; }
QDialog { background: #0b1020; }
QCheckBox { color: #e8eef9; font: 13px "Segoe UI"; }
QLabel[heading="true"] { color: #e8eef9; font: 600 15px Bahnschrift, "Segoe UI"; padding-top: 6px; }
QLabel[bad="true"] { color: #ffb45c; }
QPushButton::menu-indicator { width: 0; }
QMenu { background: #121a2d; color: #e8eef9; border: 1px solid #2c3a5c; padding: 4px; font: 14px Bahnschrift, "Segoe UI"; }
QMenu::item { padding: 8px 22px; border-radius: 4px; }
QMenu::item:selected { background: #ffb45c; color: #1a1206; }
#formatMenu { background: #121a2d; border: 1px solid #2c3a5c; border-radius: 4px; }
#formatMenu QPushButton { padding: 5px 11px; }
#formatMenu QPushButton:checked { background: #ffb45c; border-color: #ffb45c; color: #1a1206; }
QTabWidget::pane { border: 1px solid #2c3a5c; border-radius: 4px; }
QTabBar::tab { background: #121a2d; color: #94a3c4; padding: 7px 18px; border: 1px solid #2c3a5c; border-bottom: 0; font: 14px Bahnschrift, "Segoe UI"; }
QTabBar::tab:selected { background: #22304f; color: #e8eef9; }
#hint { background: #2a2113; border: 1px solid #ffb45c; border-radius: 5px; }
#hint QLabel { color: #ffd9a8; font: 14px "Segoe UI"; }
#hint QPushButton { background: transparent; border-color: transparent; color: #ffd9a8; padding: 3px 9px; }
#hint QPushButton:hover, #hint QPushButton:focus { border-color: #ffb45c; }
#place { background: #0b1020; border-top: 1px solid #18223a; }
#where { color: #e8eef9; font: 600 17px Bahnschrift, "Segoe UI"; }
QToolTip { background: #18223a; color: #e8eef9; border: 1px solid #2c3a5c; padding: 4px; }
'''


class Window(QMainWindow):
    finished = Signal(object, object)

    def __init__(self, story):
        super().__init__()
        self.story, self.items, self.links = story, {}, {}
        self.names, self.peek = Names(), None
        self.look, self.look_dialog = Look.load(), None
        self.chapter, self.home = '', None  # the place on display (a chapter, CAST or '' for the overview), and the camera in the overview
        self.accepted = set()  # shared names whose hint was closed
        self.came = '', None  # place and camera before the characters were opened
        self.pictures, self.loading = {}, set()
        self.editing = self.link_from = None
        self.top, self.generation, self.save_failed = 1, 0, False
        self.cut_pixmap = paint_cut()
        self.pool = QThreadPool(self)
        self.finished.connect(self.deliver)
        self.saver = QTimer(self, interval=400, singleShot=True)
        self.saver.timeout.connect(self.save)

        bar = QWidget(objectName='bar')
        row = QHBoxLayout(bar)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(6)

        self.buttons = []

        def button(text, action, shortcut, main=False, name=''):
            b = QPushButton(clicked=lambda: action())
            b.setProperty('main', main)
            self.buttons.append((b, text, name, shortcut))
            row.addWidget(b)
            return b

        self.scene_button = button('+ Szene', lambda: self.add_card('szene'), 'Ctrl+1', True)
        button('+ Figur', lambda: self.add_card('figur'), 'Ctrl+2', True)
        self.chapter_button = button('+ Kapitel', lambda: self.add_card('kapitel'), 'Ctrl+3', True)
        row.addSpacing(12)
        self.undo_button = button('Rückgängig', self.undo, 'Ctrl+Z')
        row.addSpacing(12)
        button('Neue Geschichte', self.new_story, 'Ctrl+N')
        button('Öffnen', self.open_dialog, 'Ctrl+O')
        self.label = QLabel(alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.label.setMinimumWidth(1)  # a long message must not force the window wider
        row.addWidget(self.label, 1)
        button('–', lambda: self.map.zoom_by(1 / 1.4), 'Ctrl+-', name='Verkleinern')
        button('+', lambda: self.map.zoom_by(1.4), 'Ctrl++', name='Vergrößern')
        button('Alles zeigen', lambda: self.map.fit(), 'Ctrl+0')
        row.addSpacing(12)
        button('Aussehen', self.open_look, 'Ctrl+T')
        self.language_button = QPushButton()
        menu = QMenu(self.language_button)
        for code, name in (('de', 'Deutsch'), ('en', 'English')):
            menu.addAction(name, lambda code=code: self.set_language(code))
        self.language_button.setMenu(menu)
        row.addWidget(self.language_button)

        place = QWidget(objectName='place')
        place.setFixedHeight(44)
        row = QGridLayout(place)
        row.setContentsMargins(10, 4, 10, 4)
        row.setColumnStretch(0, 1)
        row.setColumnStretch(2, 1)
        self.back_button = QPushButton(clicked=lambda: self.go(self.back_place()))
        row.addWidget(self.back_button, 0, 0, Qt.AlignmentFlag.AlignLeft)
        self.where = QLabel(objectName='where', textFormat=Qt.TextFormat.PlainText)
        row.addWidget(self.where, 0, 1)
        self.cast_button = QPushButton(clicked=lambda: self.go(CAST))
        row.addWidget(self.cast_button, 0, 2, Qt.AlignmentFlag.AlignRight)

        self.map = StarMap(self)
        self.format_menu = FormatMenu(self.map)
        self.hint = QFrame(objectName='hint')  # floats above the map, so nothing moves when it appears
        self.hint.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self.hint.setCursor(Qt.CursorShape.ArrowCursor)
        row = QHBoxLayout(self.hint)
        row.setContentsMargins(14, 6, 6, 6)
        self.hint_text = QLabel(textFormat=Qt.TextFormat.PlainText)
        row.addWidget(self.hint_text)
        self.hint_close = QPushButton('✕', clicked=self.close_hint)
        self.hint_close.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # a click must not interrupt typing
        row.addWidget(self.hint_close)
        self.hint.hide()
        over = QVBoxLayout(self.map)
        over.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
        over.addWidget(self.hint, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.rubber = QGraphicsPathItem()
        self.rubber.setZValue(1e9)
        self.rubber.hide()
        self.map.scene().addItem(self.rubber)

        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(bar)
        column.addWidget(place)
        column.addWidget(self.map, 1)
        self.setCentralWidget(body)
        self.setStyleSheet(STYLE)
        self.resize(1400, 880)
        self.show_texts()
        self.show_story()

    def show_texts(self):
        for b, text, name, shortcut in self.buttons:
            b.setText(tr(text))
            b.setShortcut(shortcut)  # setText drops the shortcut
            b.setAccessibleName(tr(name or text))
            keys = QKeySequence(shortcut).toString(QKeySequence.SequenceFormat.NativeText)
            b.setToolTip(f'{tr(name)} ({keys})'.strip() if name else f'({keys})')
        self.language_button.setText('Deutsch' if language.current == 'de' else 'English')
        self.language_button.setAccessibleName(tr('Sprache'))
        self.language_button.setToolTip(tr('Sprache'))
        self.format_menu.show_texts()
        self.hint_close.setToolTip(tr('Hinweis schließen'))
        self.hint_close.setAccessibleName(tr('Hinweis schließen'))
        self.check_names()
        self.show_place()
        for link in self.links.values():
            link.cut.setToolTip(tr('Verbindung lösen'))
        for item in self.views():
            item.layout()
            item.title.update()
            item.text.update()
        self.arrange()
        self.map.viewport().update()

    def open_look(self):
        if self.look_dialog:
            self.look_dialog.activateWindow()
            return
        self.look_dialog = LookDialog(self)
        self.look_dialog.finished.connect(self.look_closed)
        self.look_dialog.show()

    def look_closed(self):
        self.look_dialog = None

    def set_look(self, look):
        if look == self.look:
            return
        self.look = look
        look.save()
        self.map.sky = QPixmap()
        for item in self.views():
            for field in (item.title, item.text):
                field.show_look()
                if any(self.names.find(field.toPlainText())):
                    field.mark_names()
            item.layout()
        self.arrange()
        self.map.viewport().update()

    def set_language(self, code):
        if self.look_dialog:
            self.look_dialog.close()
        use_language(code)
        QSettings().setValue('language', code)
        self.status('')
        self.show_texts()

    def status(self, text, bad=False):
        self.label.setText(text)
        self.label.setToolTip(text)
        self.label.setProperty('bad', bad)
        self.label.style().polish(self.label)

    # ---- pictures ----
    def background(self, work, done):
        """Runs work() on a pool thread, then done(result) on the UI thread."""
        def run():
            try:
                result = work()
            except Exception:  # a broken picture must not take the app down
                result = None
            self.finished.emit(done, result)
        self.pool.start(run)

    def deliver(self, done, result):
        done(result)

    def picture(self, image_id, kind, large=False):
        """The ready pixmap, or None while it loads. Only called for visible cards, so those load first."""
        if large:
            pixmap = self.picture(image_id, f'{kind} large')
            if pixmap is not None:
                return pixmap
        key = (image_id, kind)
        pixmap = self.pictures.get(key)
        if pixmap is None and image_id and key not in self.loading:
            self.loading.add(key)
            story, generation = self.story, self.generation

            def ready(image):
                if generation == self.generation:
                    self.pictures[key] = QPixmap.fromImage(image) if image else QPixmap()
                    for item in self.views():
                        if item.is_chapter or image_id in item.card.images or any(f.image == image_id for f in item.cast):
                            item.update()

            self.background(lambda: prepare(decode(story.image(image_id)), kind), ready)
        return pixmap

    def read_pictures(self, paths, done):
        """Reads picture files in the background, then calls done([(path, image id), ...]) for the good ones."""
        generation = self.generation
        self.status(tr('Bild wird geladen …'))

        def ready(found):
            if generation != self.generation:
                return
            good = [(p, data) for p, data in found or [] if data]
            bad = [Path(p).name for p, data in found or [] if not data]
            self.status(tr('Kein lesbares Bild: {names}', names=', '.join(bad)) if bad else '', bool(bad))
            try:
                stored = [(p, self.story.add_image(data, picture_ratio(data))) for p, data in good]
            except sqlite3.Error as error:
                self.status(tr('Bild konnte nicht gespeichert werden: {error}', error=error), True)
                return
            if stored:
                done(stored)

        self.background(lambda: [(p, import_picture(p)) for p in paths], ready)

    def add_pictures(self, card_id, paths):
        def done(stored):
            if card_id in self.story.cards:
                self.change(lambda s: s.put(s.cards[card_id].with_images([image for _, image in stored])))
        self.read_pictures(paths, done)

    def choose_pictures(self, card_id):
        paths, _ = QFileDialog.getOpenFileNames(self, tr('Bilder wählen'), QSettings().value('pictures', ''), tr('Bilder') + IMAGE_FILTER)
        if paths:
            QSettings().setValue('pictures', str(Path(paths[0]).parent))
            self.add_pictures(card_id, paths)

    def show_picture(self, card_id, image_id):
        # Looking through the pictures is saved, but is not worth an undo step.
        self.story.put(replace(self.story.cards[card_id], image=image_id))
        self.sync()
        self.saver.start()

    def drop_files(self, paths, target, pos):
        if target:
            self.add_pictures(target.card.id, paths)
            return

        def done(stored):
            def add(s):
                for i, (path, image) in enumerate(stored):
                    self.new_card('figur', pos.x() + i % 6 * 230, pos.y() + i // 6 * 300, title=Path(path).stem, image=image, images=(image,))
            self.change(add)
        self.read_pictures(paths, done)

    # ---- changes ----
    def change(self, fn):
        self.editing = None
        if self.label.property('bad') and not self.save_failed:
            self.status('')
        self.story.remember()
        fn(self.story)
        self.sync()
        self.saver.start()

    def undo(self):
        if self.map.trip:
            return
        self.editing = None
        before = self.story.cards
        self.story.undo()
        after = self.story.cards
        changed = {i for i in before.keys() | after.keys() if before.get(i) is not after.get(i)}
        cards = [after.get(i) or before[i] for i in changed]
        seen = not cards or any(c.is_in(self.chapter) for c in cards) or self.peek and self.peek.card.id in changed
        place = self.chapter if seen else min(c.chapter for c in cards)  # go where the change is, or it would happen out of sight
        place = place if place in after or place == CAST else ''
        if place == self.chapter:
            self.sync()
        else:
            self.show_chapter(place)
            self.map.fit(animate=False)
        self.saver.start()

    def remove_card(self, card_id):
        inside = self.story.inside(card_id)
        if inside:
            box = QMessageBox(QMessageBox.Icon.Question, 'Storyboard', tr('Dieses Kapitel mit allen Szenen darin löschen? Szenen: {count}. Figuren bleiben im Menü „Figuren“ erhalten.', count=sum(c.kind == 'szene' for c in inside)), parent=self)
            delete = box.addButton(tr('Löschen'), QMessageBox.ButtonRole.DestructiveRole)
            box.setDefaultButton(box.addButton(tr('Abbrechen'), QMessageBox.ButtonRole.RejectRole))
            box.exec()
            if box.clickedButton() is not delete:
                return
        self.change(lambda s: s.remove(card_id))

    # ---- chapters ----
    def place_name(self, chapter):
        if chapter == CAST:
            return tr('Figuren')
        card = self.story.cards.get(chapter)
        return (card.title or tr('Kapitel ohne Titel')) if card else tr('Übersicht')

    def show_place(self):
        name = f'{tr("Kapitel")}: {self.place_name(self.chapter)}' if self.chapter in self.story.cards else self.place_name(self.chapter)
        self.where.setText(QFontMetricsF(self.where.font()).elidedText(name, Qt.TextElideMode.ElideRight, 600))
        self.back_button.setVisible(bool(self.chapter))
        self.cast_button.setVisible(self.chapter != CAST)
        self.scene_button.setEnabled(self.chapter != CAST)
        self.chapter_button.setEnabled(not self.chapter)
        back = QFontMetricsF(self.back_button.font()).elidedText(self.place_name(self.back_place()), Qt.TextElideMode.ElideRight, 220)
        for button, text, shortcut in ((self.back_button, f'← {back}', 'Alt+Left'), (self.cast_button, f'{tr("Figuren")} ({len(self.story.inside(CAST))})', 'Ctrl+4')):
            text = text.replace('&', '&&')
            if button.text() != text:
                button.setText(text)
                button.setShortcut(shortcut)  # setText drops the shortcut
                button.setToolTip(f'({QKeySequence(shortcut).toString(QKeySequence.SequenceFormat.NativeText)})')

    def back_place(self):
        return self.came[0] if self.chapter == CAST and self.came[0] in self.story.cards else ''

    def go(self, chapter):
        """Flies into a chapter, with '' back out to the overview, or with CAST to the characters."""
        if self.map.trip or chapter == self.chapter:
            return
        self.leave_details()
        if CAST in (chapter, self.chapter):
            place, camera = self.came
            self.map.fade_from_here()
            self.show_chapter(chapter)
            center, zoom = camera if camera and chapter == place else self.map.whole()
            self.map.look_at(center, zoom * (.8 if chapter == CAST else 1.25))
            self.map.travel(center, zoom)
        elif chapter:
            self.home = self.map.center, self.map.zoom
            self.map.travel(*self.map.into(self.items[chapter]), then=lambda: self.arrive(chapter))
        else:
            left, home = self.chapter, self.home
            self.map.fade_from_here()
            self.show_chapter('')
            self.map.look_at(*self.map.into(self.items[left]))
            self.map.travel(*home or self.map.whole())

    def arrive(self, chapter):
        if chapter in self.items:
            self.map.fade_from_here()
            self.show_chapter(chapter)
            self.map.fit(animate=False)

    def leave_details(self):
        self.close_peek()
        self.format_menu.hide()
        self.map.stop()
        self.map.scene().setFocusItem(None)
        self.editing = self.link_from = None
        self.map.setFocus()

    def show_chapter(self, chapter):
        self.leave_details()
        if chapter == CAST:
            self.came = self.chapter, (self.map.center, self.map.zoom)
        self.clear_map()  # a character looks different here and there
        self.chapter = chapter
        self.sync()

    def clear_map(self):
        for item in (*self.links.values(), *self.items.values()):
            self.map.scene().removeItem(item)
        self.links.clear()
        self.items.clear()

    def arrange(self):
        """Puts all characters in rows, in the order they were created."""
        if self.chapter != CAST:
            return
        items = list(self.items.values())
        per_row, y = max(1, math.ceil(math.sqrt(len(items) * 2))), 0
        for i in range(0, len(items), per_row):
            x, row = 0, items[i:i + per_row]
            for item in row:
                if item.pos() != QPointF(x, y):
                    item.setPos(x, y)
                    self.route_links(item.card.id)
                x += item.width + 50
            y += max(item.panel.bottom() for item in row) + 50

    def move_into(self, card_id, chapter):
        """Puts a card into another chapter, beside what is already there."""
        boxes = [rough_box(c, self.story.ratios) for c in self.story.inside(chapter)]
        x, y = (max(b.right() for b in boxes) + 60, min(b.top() for b in boxes)) if boxes else (0, 0)
        self.set_target(None)
        self.change(lambda s: s.put(replace(s.cards[card_id], chapter=chapter, x=x, y=y)))

    def ask_where(self, card, screen_pos):
        """The right-click menu of a scene or character: into which chapter?"""
        places = [p for p in (*([CAST] if card.kind == 'figur' else []), '', *(c.id for c in self.story.cards.values() if c.kind == 'kapitel')) if p != card.chapter]
        if card.kind == 'kapitel' or not places:
            return
        menu = QMenu(self.map)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        for place in places:
            name = QFontMetricsF(menu.font()).elidedText(self.place_name(place), Qt.TextElideMode.ElideRight, 300).replace('&', '&&')
            menu.addAction(tr('Nur unter „Figuren“ behalten') if place == CAST else tr('Verschieben nach: {place}', place=name), lambda place=place: self.move_into(card.id, place))
        menu.popup(screen_pos)

    def edit(self, card_id, field, value, style=''):
        if self.editing != (card_id, field):  # one undo step per visit to a field, not per key
            self.editing = (card_id, field)
            self.story.remember()
        self.story.put(replace(self.story.cards[card_id], **{field: value, f'{field}_style': style}))
        self.sync()
        self.saver.start()

    def new_card(self, kind, x, y, **content):
        while any(abs(c.x - x) < 30 and abs(c.y - y) < 30 for c in self.story.inside(self.chapter)):
            x, y = x + 40, y + 40
        card = Card(uuid.uuid4().hex, kind, x, y, chapter=self.chapter, **content)
        self.story.put(card)
        return card

    def add_card(self, kind, spot=None):
        """Puts a new card under the given spot, or into the middle of the view."""
        x, y = (spot.x() - STANDARD[kind] / 2, spot.y() - 20) if spot else (self.map.center.x() - 140, self.map.center.y() - 160)
        self.change(lambda s: self.new_card(kind, x, y))
        item = list(self.items.values())[-1]
        self.raise_item(item)
        if item.fixed:
            self.map.show_whole(item.sceneBoundingRect())
        self.map.setFocus()
        item.title.setFocus()

    def move_card(self, card_id, pos, width=None):
        card = self.story.cards[card_id]
        x, y = (card.x, card.y) if self.chapter == CAST else (pos.x(), pos.y())  # its place in its chapter stays
        self.change(lambda s: s.put(replace(card, x=x, y=y, width=width or card.width)))

    def views(self):
        return [*self.items.values(), *([self.peek] if self.peek else [])]

    # ---- a character next to the text that mentions it ----
    def open_peek(self, card_id, beside, y):
        self.close_peek()
        if card_id not in self.story.cards:
            return
        self.peek = item = CardItem(self, self.story.cards[card_id], peek=True)
        view = self.map.mapToScene(self.map.viewport().rect()).boundingRect()
        right, left = beside.right() + 26, beside.left() - 26 - item.width
        item.setPos(left if right + item.width > view.right() and left >= view.left() else right, y - 60)
        self.map.scene().addItem(item)
        self.raise_item(item)
        self.map.show_whole(item.sceneBoundingRect())

    def close_peek(self):
        peek, self.peek = self.peek, None
        if peek:
            self.map.scene().removeItem(peek)
        return peek is not None

    def sync(self):
        """Brings the items on the map in line with the story; untouched cards cost nothing."""
        scene, story = self.map.scene(), self.story
        before, self.names = self.names, Names(story.cards.values())
        here = {c.id: c for c in story.inside(self.chapter)}
        links = {link for link in story.links if link[0] in here and link[1] in here}
        for link in self.links.keys() - links:
            scene.removeItem(self.links.pop(link))
        for card_id in self.items.keys() - here.keys():
            scene.removeItem(self.items.pop(card_id))
        for card_id, card in here.items():
            item = self.items.get(card_id)
            if not item:
                self.items[card_id] = item = CardItem(self, card)
                scene.addItem(item)
            elif item.card is not card:
                item.show_card(card)
        if self.peek:
            card = story.cards.get(self.peek.card.id)
            if not card:
                self.close_peek()
            elif self.peek.card is not card:
                self.peek.show_card(card)
        if before.ids != self.names.ids:
            for item in self.views():
                for field in (item.title, item.text):
                    text = field.toPlainText()
                    if any(before.find(text)) or any(self.names.find(text)):
                        field.mark_names()
                        item.layout()
        casts = story.casts()
        for card_id, item in self.items.items():
            item.show_cast(casts.get(card_id, []))
        for link in links - self.links.keys():
            self.links[link] = item = LinkItem(self, link)
            scene.addItem(item)
            item.route()
        self.arrange()
        self.undo_button.setEnabled(bool(story.history))
        self.show_place()
        self.map.viewport().update()

    def raise_item(self, item):
        self.top += 1
        item.setZValue(self.top)

    # ---- links ----
    def route_links(self, card_id):
        for link, item in self.links.items():
            if card_id in link:
                item.route()

    def card_at(self, pos, skip=None):
        for item in self.map.scene().items(pos):
            item = item.owner if isinstance(item, Field) else item
            if isinstance(item, CardItem) and item is not skip:
                return item

    def set_target(self, target):
        for item in self.items.values():
            if item.target != (item is target):
                item.target = item is target
                item.update()

    def drag_link(self, source, pos):
        target = self.card_at(pos)
        self.set_target(None if target is source else target)
        self.rubber.setPath(curve(source.anchor(), QRectF(pos, pos))[0])
        self.rubber.setPen(QPen(source.color, 3))
        self.rubber.show()

    def drop_link(self, card_id, pos):
        target = self.card_at(pos)
        self.rubber.hide()
        self.set_target(None)
        if card_id not in self.story.cards:
            return
        if target:
            self.link(card_id, target.card.id)
        elif self.chapter != CAST:
            self.change(lambda s: s.connect(card_id, self.new_card('kapitel' if s.cards[card_id].kind == 'kapitel' else 'szene', pos.x(), pos.y() - 120).id))

    def link(self, a, b):
        if a != b and not self.story.linked(a, b):
            self.change(lambda s: s.connect(a, b))

    def pick_link(self, card_id):
        """Linking without dragging: pick one card's dot, then the other's."""
        first, self.link_from = self.link_from, None
        if first in self.story.cards:
            self.status('')
            self.items[first].update()
            self.link(first, card_id)
        else:
            self.link_from = card_id
            self.items[card_id].update()
            self.status(tr('Wähle jetzt den Punkt der zweiten Karte. Esc bricht ab.'))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and not self.link_from:
            self.close_peek()
        elif event.key() == Qt.Key.Key_Escape:
            first, self.link_from = self.link_from, None
            self.status('')
            if first in self.items:
                self.items[first].update()

    # ---- hint about characters with the same name ----
    def shared_names(self):
        names = Counter(c.title.strip() for c in self.story.inside(CAST))
        return [name for name, count in names.items() if name and count > 1]

    def check_names(self):
        shared = self.shared_names()
        self.accepted &= set(shared)  # once resolved, the same clash is worth a new hint
        new = [name for name in shared if name not in self.accepted]
        text = tr('Mehrere Figuren haben denselben Namen: {names}', names=', '.join(new))
        self.hint_text.setText(QFontMetricsF(self.hint_text.font()).elidedText(text, Qt.TextElideMode.ElideRight, 700))
        self.hint.setVisible(bool(new))

    def close_hint(self):
        self.accepted.update(self.shared_names())
        self.check_names()

    # ---- files ----
    def save(self):
        self.saver.stop()
        self.check_names()  # here, because this runs when typing pauses: Mira may be on the way to Miranda
        if not self.story.dirty:
            return True
        try:
            self.story.save()
        except sqlite3.Error as error:
            self.status(tr('Speichern fehlgeschlagen: {error}', error=error), True)
            self.save_failed = True
            self.saver.start(3000)
            return False
        self.saver.setInterval(400)
        if self.save_failed or not (self.link_from or self.label.property('bad')):  # keep hints and other errors readable
            self.save_failed = False
            self.status(tr('Gespeichert'))
        return True

    def may_leave(self):
        if self.save():
            return True
        box = QMessageBox(QMessageBox.Icon.Warning, 'Storyboard', tr('Die letzten Änderungen lassen sich nicht speichern. Trotzdem verwerfen?'), parent=self)
        discard = box.addButton(tr('Verwerfen'), QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(box.addButton(tr('Abbrechen'), QMessageBox.ButtonRole.RejectRole))
        box.exec()
        return box.clickedButton() is discard

    def show_story(self):
        self.generation += 1
        self.editing = self.link_from = None
        self.chapter, self.home, self.came = '', None, ('', None)
        self.accepted.clear()
        self.check_names()
        self.map.trip = self.map.veil = None
        self.pictures.clear()
        self.loading.clear()
        self.setWindowTitle(f'{self.story.path.stem} – Storyboard')
        for image_id in {i for c in self.story.cards.values() for i in c.images} - self.story.ratios.keys():  # older files
            ratio = picture_ratio(self.story.image(image_id) or b'')
            if ratio:
                self.story.set_ratio(image_id, ratio)
        self.sync()
        self.map.fit(animate=False)

    def switch(self, path):
        path = Path(path)
        if path == self.story.path or not self.may_leave():
            return
        try:
            story = Story(import_json(path) if path.suffix.lower() == '.json' else path)
        except Exception as error:
            QMessageBox.warning(self, 'Storyboard', explain(path, error))
            return
        self.pool.clear()
        self.pool.waitForDone()
        self.story.close()
        self.story = story
        # Cards of two stories never mix, not even when one file is a copy of the other.
        self.clear_map()
        self.close_peek()
        self.show_story()
        self.status('')
        QSettings().setValue('last', str(story.path))

    def new_story(self):
        path, _ = QFileDialog.getSaveFileName(self, tr('Neue Geschichte'), str(self.story.path.parent / (tr('Neue Geschichte') + '.story')), 'Storyboard (*.story)',
                                              options=QFileDialog.Option.DontConfirmOverwrite)
        if path and Path(path).exists():
            QMessageBox.information(self, 'Storyboard', tr('Diese Datei gibt es schon. Wähle einen anderen Namen oder nimm „Öffnen“.'))
        elif path:
            self.switch(path)

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, tr('Geschichte öffnen'), str(self.story.path.parent), 'Storyboard (*.story *.json)')
        if path:
            self.switch(path)

    def closeEvent(self, event):
        if not self.may_leave():
            event.ignore()
            return
        QSettings().setValue('geometry', self.saveGeometry())
        self.generation += 1
        self.pool.clear()
        self.pool.waitForDone()
        self.story.close()


def use_language(code):
    """Also translates Qt's own dialogs, such as the colour picker."""
    language.use(code)
    app = QApplication.instance()
    if getattr(app, 'translator', None):
        app.removeTranslator(app.translator)
    app.translator = QTranslator(app)
    if code == 'de' and app.translator.load('qtbase_de', QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(app.translator)


def explain(path, error):
    if 'locked' in str(error):
        return tr('„{name}“ ist schon in einem anderen Storyboard-Fenster geöffnet.', name=path.name)
    if isinstance(error, (NotAStory, sqlite3.DatabaseError, ValueError, KeyError, TypeError)) and not isinstance(error, sqlite3.OperationalError):
        return tr('„{name}“ ist keine Storyboard-Datei.', name=path.name)
    return tr('„{name}“ lässt sich nicht öffnen: {error}', name=path.name, error=error)


def first_story():
    """The file from the command line, else the last one, else a default in the documents folder."""
    default = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)) / 'Storyboard' / (tr('Meine Geschichte') + '.story')
    wanted = [Path(p) for p in (*sys.argv[1:2], QSettings().value('last')) if p and Path(p).is_file()]
    for path in (*wanted, default):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            return Story(path)
        except Exception as error:
            QMessageBox.warning(None, 'Storyboard', explain(path, error))
            if 'locked' in str(error):
                return None


def main():
    app = QApplication(sys.argv[:1])
    app.setOrganizationName('Storyboard')
    app.setApplicationName('Storyboard')
    system = 'de' if QLocale.system().language() == QLocale.Language.German else 'en'
    use_language(QSettings().value('language', system))
    app.setWindowIcon(QIcon(str(Path(__file__).with_name('storyboard.ico'))))
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    story = first_story()
    if not story:
        return 1
    QSettings().setValue('last', str(story.path))
    window = Window(story)
    geometry = QSettings().value('geometry')
    if geometry:
        window.restoreGeometry(geometry)
    window.show()
    window.map.fit(animate=False)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
