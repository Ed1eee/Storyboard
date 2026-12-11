"""Plays through the app with simulated mouse and keyboard. Start: .venv\\Scripts\\python -m unittest"""
import re
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox

import language
from story import CAST, Story, styles_to_text, text_to_styles
from storyboard import Look, Window

app = QApplication.instance() or QApplication([])
app.setOrganizationName('StoryboardTest')  # keep the real settings untouched
LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier


def wait(ms):
    # Not QTest.qWait: it keeps Python's global lock and would stall the image loading threads.
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(.002)


class AppTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.w = self.window(self.dir / 'a.story')

    def window(self, path):
        w = Window(Story(path))
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.resize(1400, 900)
        w.show()
        self.addCleanup(w.close)
        return w

    def press(self, text):
        button = next(b for b in self.w.findChildren(type(self.w.undo_button)) if b.text() == text)
        QTest.mouseClick(button, LEFT)

    def at(self, item, point):
        return self.w.map.mapFromScene(item.mapToScene(point))

    def click(self, item, point):
        QTest.mouseClick(self.w.map.viewport(), LEFT, NONE, self.at(item, point))
        wait(5)

    def drag(self, start, end):
        view = self.w.map.viewport()
        QTest.mousePress(view, LEFT, NONE, start)
        for i in range(1, 5):
            QTest.mouseMove(view, start + (end - start) * i / 4)
        QTest.mouseRelease(view, LEFT, NONE, end)
        wait(5)

    def type(self, text):
        QTest.keyClicks(self.w.map.viewport(), text)

    def key(self, key, modifier=NONE):
        QTest.keyClick(self.w.map.viewport(), key, modifier)
        wait(5)

    def item(self, i):
        return list(self.w.items.values())[i]

    def picture(self, name):
        image = QImage(2000, 1000, QImage.Format.Format_RGB32)
        image.fill(QColor('#cc3344'))
        image.save(str(self.dir / name))
        return str(self.dir / name)

    def scene_and_figure(self):
        self.press('+ Szene')
        self.type('Wald')
        self.drag(self.at(self.item(0), QPointF(60, 15)), QPoint(250, 150))
        self.press('+ Figur')
        self.type('Mira')

    def test_write_link_and_reopen(self):
        self.scene_and_figure()
        self.key(Qt.Key.Key_Return)
        self.type('Pilotin')
        scene, figure = self.item(0), self.item(1)
        self.drag(self.at(figure, figure.port), self.at(scene, scene.pic.center()))
        self.assertEqual([f.title for f in scene.cast], ['Mira'])
        self.drag(self.at(scene, scene.port), QPoint(1000, 300))  # into the void: new linked scene
        self.assertEqual((len(self.w.items), len(self.w.links)), (3, 2))
        self.click(figure, figure.port)
        self.click(self.item(2), self.item(2).port)
        self.assertEqual(len(self.w.links), 3)
        cards, links = self.w.story.cards, self.w.story.links
        self.w.close()
        self.w = self.window(self.dir / 'a.story')
        self.assertEqual((self.w.story.cards, self.w.story.links), (cards, links))
        self.assertEqual([(c.title, c.text) for c in cards.values()], [('Wald', ''), ('Mira', 'Pilotin'), ('', '')])

    def test_move_delete_cut_and_undo(self):
        self.scene_and_figure()
        scene, figure = self.item(0), self.item(1)
        self.w.link(scene.card.id, figure.card.id)
        before = dict(self.w.story.cards)
        self.drag(self.at(scene, QPointF(60, 15)), self.at(scene, QPointF(160, 95)))
        moved = self.w.story.cards[scene.card.id]
        self.assertAlmostEqual(moved.x - before[moved.id].x, 100, delta=2)
        self.press('Rückgängig')
        self.assertEqual(self.w.story.cards, before)
        cut = next(iter(self.w.links.values())).cut
        self.click(cut, QPointF(0, 0))
        self.assertEqual(len(self.w.links), 0)
        self.press('Rückgängig')
        self.click(scene, scene.del_rect.center())
        self.assertEqual((len(self.w.items), len(self.w.links)), (1, 0))
        self.press('Rückgängig')
        self.assertEqual((len(self.w.items), len(self.w.links)), (2, 1))

    def test_keyboard_only(self):
        self.scene_and_figure()
        self.key(Qt.Key.Key_Escape)
        x = self.item(1).card.x
        self.key(Qt.Key.Key_Right)
        self.assertEqual(self.item(1).card.x, x + 20)
        self.key(Qt.Key.Key_V)
        self.item(0).setFocus()
        self.key(Qt.Key.Key_V)
        self.assertEqual(len(self.w.links), 1)
        self.key(Qt.Key.Key_Delete)
        self.assertEqual(len(self.w.items), 1)

    def test_pictures(self):
        self.scene_and_figure()
        self.w.drop_files([self.picture('Orlo.png')], None, QPointF(500, 0))
        wait(400)
        self.assertEqual(self.item(2).card.title, 'Orlo')
        with patch.object(QFileDialog, 'getOpenFileNames', return_value=([self.picture('b.jpg')], '')):
            self.click(self.item(0), self.item(0).pic.center())
        wait(400)
        self.assertTrue(self.item(0).card.image)
        self.assertEqual(self.w.grab().toImage().pixelColor(self.w.map.mapTo(self.w, self.at(self.item(0), self.item(0).pic.center()))).name()[1], 'c')
        (self.dir / 'kaputt.png').write_text('x')
        self.w.drop_files([str(self.dir / 'kaputt.png')], self.item(0), QPointF())
        wait(200)
        self.assertIn('kaputt.png', self.w.label.text())

    def test_many_pictures_on_one_card(self):
        self.scene_and_figure()
        paths = []
        for i, color in enumerate(('#ff0000', '#00ff00', '#0000ff', '#ffffff', '#888888', '#00ffff')):
            image = QImage(300, 300, QImage.Format.Format_RGB32)
            image.fill(QColor(color))
            image.save(str(self.dir / f'{i}.png'))
            paths.append(str(self.dir / f'{i}.png'))
        item = self.item(1)
        self.w.drop_files(paths[:2], item, QPointF())
        wait(300)
        with patch.object(QFileDialog, 'getOpenFileNames', return_value=(paths[2:], '')):
            self.click(item, item.add_rect.center())
        wait(400)
        images = item.card.images
        self.assertEqual((len(images), item.card.image), (6, images[2]))
        self.assertGreater(item.title.y(), item.add_rect.bottom())
        steps = len(self.w.story.history)
        self.click(item, item.tiles[5][0].center())
        self.assertEqual(item.card.image, images[5])
        self.assertEqual(len(self.w.story.history), steps)
        self.click(item, item.tiles[5][0].topRight())  # the x of the picture on display
        self.assertEqual((item.card.images, item.card.image), (images[:5], images[4]))
        self.press('Rückgängig')
        self.assertEqual(len(item.card.images), 6)
        self.w.close()
        self.w = self.window(self.dir / 'a.story')
        self.assertEqual(self.item(1).card.images, images)

    def test_pictures_are_never_cropped(self):
        self.scene_and_figure()
        for width, height in ((1600, 400), (500, 700), (300, 3000)):
            image = QImage(width, height, QImage.Format.Format_RGB32)
            image.fill(QColor('#00ff00'))
            for x in (0, width - width // 8):  # red stripes left and right, which cropping would remove
                for px in range(x, x + width // 8):
                    for py in range(0, height):
                        image.setPixelColor(px, py, QColor('#ff0000'))
            path = str(self.dir / f'{width}.png')
            image.save(path)
            for item in (self.item(0), self.item(1)):
                self.w.add_pictures(item.card.id, [path])
                wait(500)
                self.w.raise_item(item)
                self.w.map.fit(animate=False)
                self.assertAlmostEqual(item.pic.width() / item.pic.height(), width / height, delta=.02)
                self.assertLessEqual(item.pic.width(), item.width)
                shot = self.w.map.viewport().grab().toImage()
                for x, color in ((.06, 'r'), (.5, 'g'), (.94, 'r')):
                    for y in (.05, .95):
                        spot = self.at(item, item.pic.topLeft() + QPointF(item.pic.width() * x, item.pic.height() * y))
                        pixel = shot.pixelColor(spot)
                        self.assertEqual('r' if pixel.red() > pixel.green() else 'g', color, (width, height, x, y))

    def test_text_style(self):
        self.addCleanup(lambda: Look().save())
        self.scene_and_figure()
        scene = self.item(0)
        self.w.edit(scene.card.id, 'text', 'Mira landet')
        height, steps = scene.panel.height(), len(self.w.story.history)
        self.press('Aussehen')
        controls = self.w.look_dialog.controls
        controls['text_size'][0].setValue(30)
        controls['title_size'][0].setValue(40)
        controls['text_bold'][0].setChecked(True)
        self.w.look_dialog.use(replace(self.w.look, name_color='#00ff88', text_color='#ffee00'))
        self.assertEqual((scene.text.font().pixelSize(), scene.title.font().pixelSize(), scene.text.font().bold()), (30, 40, True))
        self.assertGreater(scene.panel.height(), height)
        marks = scene.text.document().firstBlock().layout().formats()
        self.assertEqual(marks[0].format.foreground().color().name(), '#00ff88')
        self.assertEqual((len(self.w.story.history), scene.card.text), (steps, 'Mira landet'))
        self.assertEqual(Look.load(), self.w.look)
        self.w.look_dialog.use(Look())
        self.assertEqual(controls['text_size'][0].value(), 13)
        self.w.look_dialog.close()
        self.assertIsNone(self.w.look_dialog)
        QSettings().setValue('look/text_size', 'kaputt')
        QSettings().setValue('look/text_color', 'nix')
        self.assertEqual(Look.load(), Look())

    def select(self, item, first, last):
        line = item.text.document().firstBlock().layout().lineAt(0)
        a, b = (item.text.pos() + QPointF(line.cursorToX(i)[0] + 4, 14) for i in (first, last))
        self.drag(self.at(item, a), self.at(item, b))

    def test_format_selected_text(self):
        self.scene_and_figure()
        scene, menu = self.item(0), self.w.format_menu
        self.w.edit(scene.card.id, 'text', 'Ein roter Stern')
        self.w.move_card(scene.card.id, QPointF(-400, -300))
        self.click(scene, scene.text.pos() + QPointF(20, 15))
        self.assertFalse(menu.isVisible())
        self.select(scene, 4, 9)
        self.assertEqual(scene.text.textCursor().selectedText(), 'roter')
        self.assertTrue(menu.isVisible())
        steps = len(self.w.story.history)
        QTest.mouseClick(menu.swatches[1], LEFT)
        QTest.mouseClick(menu.toggles['bold'], LEFT)
        menu.size_box.setCurrentIndex(menu.size_box.findData(32))
        menu.size_box.activated.emit(menu.size_box.currentIndex())
        self.assertEqual(text_to_styles(scene.card.text_style), [(4, 5, {'color': '#ff6b6b', 'bold': True, 'size': 32})])
        self.assertEqual((scene.card.text, len(self.w.story.history)), ('Ein roter Stern', steps + 3))
        self.assertTrue(menu.isVisible() and menu.toggles['bold'].isChecked())
        self.assertEqual(scene.text.textCursor().selectedText(), 'roter')
        self.key(Qt.Key.Key_I, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(text_to_styles(scene.card.text_style)[0][2]['italic'])
        self.key(Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertNotIn('italic', scene.card.text_style)
        self.select(scene, 0, 3)
        self.assertTrue(menu.isVisible())
        self.key(Qt.Key.Key_Escape)
        self.assertFalse(menu.isVisible())
        self.assertIs(self.w.map.scene().focusItem(), scene.text)
        style = scene.card.text_style
        self.w.set_look(replace(self.w.look, text_size=20))  # the standard changes, the passage keeps its own size
        self.addCleanup(lambda: Look().save())
        self.assertEqual(scene.card.text_style, style)
        self.w.close()
        self.w = self.window(self.dir / 'a.story')
        scene, menu = self.item(0), self.w.format_menu
        self.assertEqual((scene.card.text_style, scene.text.style()), (style, style))
        self.assertFalse(scene.text.document().isUndoAvailable())
        self.select(scene, 5, 8)
        QTest.mouseClick(menu.reset, LEFT)
        self.assertEqual([run[:2] for run in text_to_styles(scene.card.text_style)], [(4, 1), (8, 1)])
        self.type('x')  # typing replaces the selection and closes the menu
        self.assertEqual((scene.card.text, menu.isVisible()), ('Ein rxr Stern', False))
        self.press('Rückgängig')
        self.press('Rückgängig')
        self.assertEqual((scene.card.text, scene.text.style()), ('Ein roter Stern', style))
        self.w.map.pan = None
        self.select(scene, 0, 3)
        QTest.mouseClick(self.w.map.viewport(), LEFT, NONE, QPoint(1300, 800))
        self.assertFalse(menu.isVisible())

    def test_chosen_colour_wins_over_the_name_colour(self):
        self.scene_and_figure()
        scene = self.item(0)
        self.w.edit(scene.card.id, 'text', 'Mira', styles_to_text([(0, 4, {'color': '#00ff00'})]))
        marks = scene.text.document().firstBlock().layout().formats()
        self.assertTrue(marks[0].format.fontUnderline())
        self.assertNotEqual(marks[0].format.foreground().color().name(), '#c08bff')

    def test_align_lines(self):
        self.scene_and_figure()
        scene, menu = self.item(0), self.w.format_menu
        self.w.move_card(scene.card.id, QPointF(-400, -300))
        self.w.edit(scene.card.id, 'text', 'Eins\nZwei\nDrei')
        self.click(scene, scene.text.pos() + QPointF(20, 15))
        self.select(scene, 1, 3)
        self.assertTrue(menu.aligns['left'].isChecked())
        steps = len(self.w.story.history)
        QTest.mouseClick(menu.aligns['right'], LEFT)
        self.assertTrue(menu.aligns['right'].isChecked() and not menu.aligns['left'].isChecked())
        self.assertEqual(text_to_styles(scene.card.text_style), [(0, 5, {'align': 'right'})])
        self.assertEqual(len(self.w.story.history), steps + 1)
        self.assertGreater(scene.text.document().firstBlock().layout().lineAt(0).naturalTextRect().left(), 200)
        style = scene.card.text_style
        self.w.close()
        self.w = self.window(self.dir / 'a.story')
        field = self.item(0).text
        self.assertEqual(field.style(), style)  # only the first line, not the one after it
        for runs in ([(5, 5, {'align': 'center'})], [(10, 5, {'align': 'right'})], [(0, 15, {'align': 'center'})], [(0, 2, {'bold': True}), (0, 5, {'align': 'center'})]):
            field.show_value('Eins\nZwei\nDrei', styles_to_text(runs))
            self.assertEqual(text_to_styles(field.style()), runs)

    def test_space_colours(self):
        self.addCleanup(lambda: Look().save())
        corner = lambda: self.w.map.viewport().grab().toImage().pixelColor(5, 5)
        before = corner()
        self.press('Aussehen')
        dialog = self.w.look_dialog
        dialog.use(replace(self.w.look, space_color='#ff0000', glow1_color='#ff0000', glow2_color='#ff0000', glow3_color='#ff0000', text_size=20))
        self.assertGreater(corner().red(), 200)
        dialog.restore(True)  # the space page only
        self.assertEqual((self.w.look.space_color, self.w.look.text_size), (Look().space_color, 20))
        self.assertEqual(corner(), before)
        dialog.close()

    def test_chapters(self):
        self.scene_and_figure()
        self.press('+ Kapitel')
        self.type('Der Absturz')
        scene, figure, chapter = self.w.items
        self.w.move_card(chapter, QPointF(300, 0))
        self.w.link(scene, figure)
        self.w.map.fit(animate=False)
        self.assertEqual((self.w.where.text(), self.w.back_button.isVisible()), ('Übersicht', False))
        item = self.w.items[scene]
        self.w.raise_item(item)
        self.drag(self.at(item, QPointF(60, 15)), self.at(self.w.items[chapter], QPointF(200, 60)))
        self.assertEqual((self.w.story.cards[scene].chapter, set(self.w.items)), (chapter, {figure, chapter}))
        home = self.w.map.center, self.w.map.zoom

        spot = self.at(self.w.items[chapter], self.w.items[chapter].pic.center())
        QTest.mouseDClick(self.w.map.viewport(), LEFT, NONE, spot)
        QTest.mouseRelease(self.w.map.viewport(), LEFT, NONE, spot)
        zooms, end = [], time.monotonic() + 1.4
        while time.monotonic() < end:
            wait(15)
            if not self.w.chapter:
                zooms.append(self.w.map.zoom)
        self.assertGreater(len(zooms), 10)
        self.assertEqual(zooms, sorted(zooms))  # only ever closer
        self.assertEqual((self.w.chapter, set(self.w.items), self.w.where.text()), (chapter, {scene}, 'Kapitel: Der Absturz'))
        self.assertTrue(self.w.back_button.isVisible() and not self.w.chapter_button.isEnabled())
        self.assertFalse(self.w.map.clock.isActive() or self.w.map.trip or self.w.map.veil)

        # The character lives in the overview and is recognized here all the same.
        item = self.w.items[scene]
        self.assertEqual([f.id for f in item.cast], [figure])
        self.w.edit(scene, 'text', 'Mira wacht auf')
        marks = item.text.document().firstBlock().layout().formats()
        self.assertEqual([(m.start, m.length) for m in marks], [(0, 4)])
        self.click(item, item.text.pos() + QPointF(15, 15))
        self.assertEqual((self.w.peek.card.id, self.w.peek.origin), (figure, 'Aus: Übersicht'))
        self.w.edit(figure, 'text', 'Pilotin')
        self.press('Rückgängig')  # seen in the peek, so there is no reason to leave the chapter
        self.assertEqual((self.w.peek.text.toPlainText(), self.w.chapter), ('', chapter))
        self.press('+ Figur')
        self.assertEqual([c.chapter for c in self.w.story.cards.values()], [chapter, '', '', chapter])

        self.w.back_button.click()
        wait(1000)
        self.assertEqual((self.w.chapter, set(self.w.items)), ('', {figure, chapter}))
        self.assertEqual((self.w.map.center, self.w.map.zoom), home)
        self.w.close()
        self.w = self.window(self.dir / 'a.story')
        self.assertEqual(len(self.w.items), 2)

    def test_chapter_moves_deletes_and_undo(self):
        self.scene_and_figure()
        self.press('+ Kapitel')
        scene, figure, chapter = self.w.items
        self.w.move_into(scene, chapter)
        self.w.go(chapter)
        wait(1100)
        self.w.ask_where(self.w.story.cards[scene], QPoint(200, 200))
        menu = QApplication.activePopupWidget()
        self.assertEqual([a.text() for a in menu.actions()], ['Verschieben nach: Übersicht'])
        menu.actions()[0].trigger()
        menu.close()
        self.assertEqual((self.w.chapter, len(self.w.items)), (chapter, 0))
        self.press('Rückgängig')
        self.assertEqual((self.w.chapter, set(self.w.items)), (chapter, {scene}))
        self.press('Rückgängig')  # what is undone is brought into view
        self.assertEqual((self.w.chapter, set(self.w.items)), ('', {scene, figure, chapter}))
        self.w.move_into(scene, chapter)
        for answer, left in (('Abbrechen', 3), ('Löschen', 1)):
            with patch.object(QMessageBox, 'exec', lambda box: None), \
                    patch.object(QMessageBox, 'clickedButton', lambda box: next(b for b in box.buttons() if b.text() == answer)):
                self.w.remove_card(chapter)
            self.assertEqual(len(self.w.story.cards), left)
        self.press('Rückgängig')
        self.assertEqual(len(self.w.story.cards), 3)

    def test_all_characters(self):
        self.scene_and_figure()
        self.press('+ Kapitel')
        self.type('Eins')
        scene, mira, chapter = self.w.items
        self.w.go(chapter)
        wait(1100)
        self.press('+ Figur')
        self.type('Bo')
        bo = list(self.w.items)[-1]
        spot, camera = self.w.items[bo].pos(), (self.w.map.center, self.w.map.zoom)
        self.press('Figuren (2)')
        wait(1000)
        self.assertEqual((self.w.where.text(), list(self.w.items)), ('Figuren', [mira, bo]))  # from wherever they are
        self.assertEqual([i.origin for i in self.w.items.values()], ['Aus: Übersicht', 'Aus: Eins'])
        self.assertFalse(self.w.scene_button.isEnabled() or self.w.chapter_button.isEnabled() or self.w.cast_button.isVisible())

        item, steps = self.w.items[bo], len(self.w.story.history)  # dragging changes nothing
        pos = item.pos()
        self.drag(self.at(item, item.panel.topLeft() + QPointF(20, 25)), QPoint(300, 600))
        self.assertEqual((item.pos(), len(self.w.story.history)), (pos, steps))
        self.w.edit(bo, 'text', 'Kennt Mira')
        self.w.move_card(bo, QPointF(5, 5), 260)
        self.assertEqual((self.w.story.cards[bo].x, self.w.story.cards[bo].y, self.w.story.cards[bo].width), (spot.x(), spot.y(), 260))
        self.w.drop_link(bo, QPointF(5000, 5000))  # no scene out of sight
        self.assertEqual(len(self.w.story.cards), 4)

        menu = self.double_click(QPoint(60, 60))
        self.assertEqual([a.text() for a in menu.actions()], ['+ Figur'])
        menu.close()
        self.press('+ Figur')
        self.type('Neu')
        new = self.w.story.cards[list(self.w.items)[-1]]
        self.assertEqual((new.title, new.chapter, self.w.items[new.id].origin), ('Neu', CAST, ''))
        boxes = [i.sceneBoundingRect().adjusted(16, 16, -16, -16) for i in self.w.items.values()]
        self.assertFalse(any(a.intersects(b) for n, a in enumerate(boxes) for b in boxes[:n]))

        self.assertEqual(self.w.back_button.text(), '← Eins')
        self.w.back_button.click()
        wait(1000)
        self.assertEqual((self.w.chapter, list(self.w.items)), (chapter, [bo]))
        self.assertEqual((self.w.items[bo].pos(), self.w.items[bo].card.text), (spot, 'Kennt Mira'))
        self.assertEqual((self.w.map.center, self.w.map.zoom), camera)
        self.assertEqual(self.w.back_button.text(), '← Übersicht')
        self.w.move_into(bo, CAST)
        self.assertEqual(len(self.w.items), 0)
        self.press('Rückgängig')
        self.assertEqual(list(self.w.items), [bo])
        self.w.back_button.click()
        wait(1000)
        self.assertEqual(set(self.w.items), {scene, mira, chapter})

    def test_hint_about_the_same_name(self):
        self.scene_and_figure()
        self.press('+ Figur')
        self.type('Mira')
        self.assertFalse(self.w.hint.isVisible())  # not while typing
        wait(500)
        self.assertTrue(self.w.hint.isVisible())
        self.assertIn(': Mira', self.w.hint_text.text())
        self.type('nda')  # goes on as if nothing had happened
        self.assertEqual(self.item(2).card.title, 'Miranda')
        wait(500)
        self.assertFalse(self.w.hint.isVisible())
        for _ in 'nda':
            self.key(Qt.Key.Key_Backspace)
        wait(500)
        self.assertTrue(self.w.hint.isVisible())
        QTest.mouseClick(self.w.hint_close, LEFT)
        self.assertFalse(self.w.hint.isVisible())
        self.key(Qt.Key.Key_Return)
        self.type('Text')
        wait(500)
        self.assertFalse(self.w.hint.isVisible())  # closed stays closed
        self.assertEqual(self.item(2).card.text, 'Text')
        self.w.edit(self.item(2).card.id, 'title', 'Bo')
        self.w.edit(self.item(0).card.id, 'title', 'Bo')  # a scene may share a name
        wait(500)
        self.assertFalse(self.w.hint.isVisible())
        self.w.edit(self.item(2).card.id, 'title', 'Mira ')
        wait(500)
        self.assertTrue(self.w.hint.isVisible())  # a new clash

    def test_resize_at_every_corner(self):
        self.scene_and_figure()
        self.drag(self.at(self.item(0), QPointF(60, 15)), QPoint(500, 350))
        self.w.map.zoom = .8
        self.w.map.apply()
        for item in (self.item(0), self.item(1)):
            for index, (_, sx, sy) in enumerate(item.corners()):
                self.w.raise_item(item)
                opposite = item.mapToScene(item.corners()[3 - index][0])
                width, start = item.width, self.at(item, item.corners()[index][0])
                self.drag(start, start + QPoint(40 * sx, 30 * sy))
                self.assertGreater(item.width, width)
                self.assertEqual(item.card.width, item.width)
                self.assertLess((item.mapToScene(item.corners()[3 - index][0]) - opposite).manhattanLength(), 1)
                self.press('Rückgängig')
                self.assertEqual(item.width, width)
            start = self.at(item, item.corners()[3][0])
            self.drag(start, start - QPoint(600, 600))
            self.assertEqual(item.width, 200 if item.scene_card else 150)

    def test_names_are_marked_and_open_the_character(self):
        self.scene_and_figure()
        scene, figure = self.item(0), self.item(1)
        self.click(scene, scene.text.pos() + QPointF(20, 15))
        self.type('Hier ist Miras Schiff')
        marks = scene.text.document().firstBlock().layout().formats()
        self.assertEqual([(f.start, f.length, f.format.fontUnderline(), f.format.fontWeight()) for f in marks], [(9, 5, True, 700)])
        self.assertEqual(scene.card.text, 'Hier ist Miras Schiff')
        steps = len(self.w.story.history)
        line = scene.text.document().firstBlock().layout().lineAt(0)
        spot = scene.text.pos() + QPointF(line.cursorToX(11)[0] + 4, 14)
        self.click(scene, scene.text.pos() + QPointF(line.cursorToX(2)[0] + 4, 14))
        self.assertIsNone(self.w.peek)  # an ordinary word
        self.click(scene, spot)
        peek = self.w.peek
        self.assertEqual(peek.card, figure.card)
        self.assertFalse(peek.mapRectToScene(peek.panel).intersects(scene.mapRectToScene(scene.panel)))
        self.assertEqual(len(self.w.story.history), steps)
        place = figure.pos()
        self.click(peek, peek.text.pos() + QPointF(60, 15))
        self.type('Pilotin')
        self.assertEqual((figure.card.text, figure.text.toPlainText(), figure.pos()), ('Pilotin', 'Pilotin', place))
        self.key(Qt.Key.Key_Escape)
        self.assertIsNone(self.w.peek)
        figure.title.setPlainText('Juno')  # renamed: the old name is no longer marked
        self.assertEqual(scene.text.document().firstBlock().layout().formats(), [])
        scene.text.setPlainText('Juno geht')
        self.assertEqual(len(scene.text.document().firstBlock().layout().formats()), 1)
        self.w.open_peek(figure.card.id, scene.mapRectToScene(scene.panel), 0)
        self.w.change(lambda s: s.remove(figure.card.id))
        self.assertIsNone(self.w.peek)
        self.assertEqual(scene.text.document().firstBlock().layout().formats(), [])

    def test_switching_files(self):
        self.scene_and_figure()
        self.w.switch(self.dir / 'b.story')
        self.assertEqual((len(self.w.items), self.w.windowTitle()), (0, 'b – Storyboard'))
        with patch.object(QMessageBox, 'warning') as warning:
            (self.dir / 'falsch.story').write_text('nix ' * 500)
            self.w.switch(self.dir / 'falsch.story')
        warning.assert_called_once()
        self.assertEqual(self.w.story.path.name, 'b.story')
        self.w.switch(self.dir / 'a.story')
        self.assertEqual([i.card.title for i in self.w.items.values()], ['Wald', 'Mira'])

    def double_click(self, pos):
        view = self.w.map.viewport()
        QTest.mouseClick(view, LEFT, NONE, pos)
        QTest.mouseDClick(view, LEFT, NONE, pos)
        QTest.mouseRelease(view, LEFT, NONE, pos)  # mouseDClick leaves the button down
        wait(30)
        return next((m for m in self.w.map.findChildren(QMenu) if m.isVisible()), None)

    def test_double_click_asks_what_to_add(self):
        for entry, kind, pos in ((0, 'szene', QPoint(300, 250)), (1, 'figur', QPoint(900, 300)), (2, 'kapitel', QPoint(650, 300))):
            menu = self.double_click(pos)
            self.assertEqual([a.text() for a in menu.actions()], ['+ Szene', '+ Figur', '+ Kapitel'])
            self.assertEqual(len(self.w.items), entry)  # nothing is added before choosing
            QTest.mouseClick(menu, LEFT, NONE, menu.actionGeometry(menu.actions()[entry]).center())
            wait(30)
            self.assertEqual(self.item(entry).card.kind, kind)
            self.assertIs(self.w.card_at(self.w.map.mapToScene(pos)), self.item(entry))
            self.type('Neu')
            self.assertEqual(self.item(entry).card.title, 'Neu')
        self.assertIsNone(self.double_click(self.at(self.item(0), self.item(0).title.pos() + QPointF(20, 12))))
        menu = self.double_click(QPoint(600, 700))
        QTest.keyClick(menu, Qt.Key.Key_Escape)
        self.assertEqual(len(self.w.items), 3)

    def test_language(self):
        self.addCleanup(language.use, 'de')
        self.scene_and_figure()
        self.w.set_language('en')
        self.press('Undo')
        self.press('+ Character')
        self.assertEqual(self.w.language_button.text(), 'English')
        self.w.save()
        self.assertEqual(self.w.label.text(), 'Saved')
        self.w.set_language('de')
        self.press('Rückgängig')

    def test_every_text_is_translated(self):
        source = Path(__file__).with_name('storyboard.py').read_text('utf-8')
        umlauts = re.findall(r"'([^'\n]*[äöüÄÖÜß„][^'\n]*)'", source)
        self.assertTrue(umlauts)
        for text in umlauts:
            self.assertIn(text.replace('\\n', '\n'), language.ENGLISH)
        for text in re.findall(r"tr\('([^'\n]+)'", source):
            self.assertIn(text, language.ENGLISH)
        for german, english in language.ENGLISH.items():
            self.assertEqual(re.findall(r'{\w+}', german), re.findall(r'{\w+}', english))

    def test_zoom_keeps_the_point_under_the_cursor(self):
        view, cursor = self.w.map, QPointF(300, 200)
        before = view.center + (cursor - QPointF(view.viewport().rect().center())) / view.zoom
        view.zoom_by(2, cursor)
        wait(700)
        after = view.center + (cursor - QPointF(view.viewport().rect().center())) / view.zoom
        self.assertAlmostEqual(view.zoom, 2)
        self.assertLess((after - before).manhattanLength(), .01)


if __name__ == '__main__':
    unittest.main()
