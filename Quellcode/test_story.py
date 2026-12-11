"""Start: .venv\\Scripts\\python -m unittest"""
import base64
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from story import APP_ID_1, CAST, Card, Names, NotAStory, Story, import_json, styles_to_text, text_to_styles


class StoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def open(self, name='a.story'):
        story = Story(self.dir / name)
        self.addCleanup(story.close)
        return story

    def filled(self):
        s = self.open()
        for card in (Card('s1', 'szene', 0, 0, 'Wald'), Card('s2', 'szene', 9, 9), Card('f1', 'figur', 1, 1, 'Mira')):
            s.put(card)
        s.connect('s1', 's2')
        s.connect('f1', 's1')
        return s

    def test_links_and_casts(self):
        s = self.filled()
        s.connect('s2', 's1')
        s.connect('s1', 's1')
        self.assertEqual(s.links, {('s1', 's2'), ('f1', 's1')})
        self.assertEqual({k: [f.id for f in v] for k, v in s.casts().items()}, {'s1': ['f1']})

    def test_save_and_reopen(self):
        s = self.filled()
        used, unused = s.add_image(b'used'), s.add_image(b'unused')
        s.put(replace(s.cards['f1'].with_images([used]), width=300))
        self.assertTrue(s.dirty)
        s.save()
        self.assertFalse(s.dirty)
        s.put(replace(s.cards['s1'], text='neu'))
        s.remove('s2')
        s.save()
        s.close()
        again = self.open()
        self.assertEqual((again.cards, again.links), (s.cards, s.links))
        self.assertEqual(again.cards['s1'].text, 'neu')
        self.assertEqual((again.image(used), again.image(unused)), (b'used', None))

    def test_many_pictures_on_a_card(self):
        card = Card('a', 'figur', 0, 0).with_images(['1', '2']).with_images(['2', '3', '3'])
        self.assertEqual((card.images, card.image), (('1', '2', '3'), '3'))
        self.assertEqual(card.with_images(['1']).image, '1')
        self.assertEqual(card.without_image('3').image, '2')
        self.assertEqual(card.without_image('1').image, '3')
        empty = card.without_image('1').without_image('2').without_image('3')
        self.assertEqual((empty.images, empty.image), ((), ''))

    def test_old_files_are_taken_over(self):
        db = sqlite3.connect(self.dir / 'alt.story')
        db.executescript(f'''PRAGMA application_id={APP_ID_1};
            CREATE TABLE image(id TEXT PRIMARY KEY, data BLOB);
            CREATE TABLE card(id TEXT PRIMARY KEY, kind TEXT, x REAL, y REAL, title TEXT, text TEXT, image TEXT);
            CREATE TABLE link(a TEXT, b TEXT, PRIMARY KEY(a, b));
            INSERT INTO image VALUES('pic', x'0102');
            INSERT INTO card VALUES('a', 'figur', 1, 2, 'Mira', 'Pilotin', 'pic'), ('b', 'szene', 3, 4, 'Wald', '', '');
            INSERT INTO link VALUES('a', 'b');''')
        db.close()
        for _ in range(2):
            s = self.open('alt.story')
            self.assertEqual(s.cards, {'a': Card('a', 'figur', 1, 2, 'Mira', 'Pilotin', 'pic', ('pic',)), 'b': Card('b', 'szene', 3, 4, 'Wald')})
            self.assertEqual((s.image('pic'), s.links), (b'\x01\x02', {('a', 'b')}))
            s.close()

    def test_chapters(self):
        s = self.filled()
        scene, figure = (next(c.id for c in s.cards.values() if c.kind == kind) for kind in ('szene', 'figur'))
        s.connect(scene, figure)
        others = set(s.cards) - {figure}
        s.put(Card('k', 'kapitel', 0, 0, 'Eins'))
        s.put(replace(s.cards[figure], chapter='k'))
        s.connect('k', scene)
        self.assertEqual([f.id for f in s.casts()[scene]], [figure])  # links reach across chapters
        self.assertEqual([c.id for c in s.inside('k')], [figure])
        s.save()
        s.close()
        s = self.open()
        self.assertEqual(s.cards[figure].chapter, 'k')
        s.remember()
        s.remove('k')
        self.assertEqual((set(s.cards), s.cards[figure].chapter), (others | {figure}, CAST))  # characters outlive their chapter
        self.assertFalse([link for link in s.links if 'k' in link])
        s.save()
        s.close()
        s = self.open()
        self.assertEqual(s.cards[figure].chapter, CAST)
        self.assertIn(figure, [c.id for c in s.inside(CAST)])
        self.assertNotIn(figure, [c.id for c in s.inside('')])
        s.put(replace(s.cards[scene], chapter='weg'))
        s.save()
        s.close()
        self.assertEqual(self.open().cards[scene].chapter, '')  # never lost in a chapter that does not exist

    def test_styles(self):
        red, big = {'color': '#ff0000'}, {'size': 30, 'bold': True}
        text = styles_to_text([(0, 2, {}), (2, 3, red), (5, 1, red), (6, 2, big), (9, 1, big)])
        self.assertEqual(text_to_styles(text), [(2, 4, red), (6, 2, big), (9, 1, big)])
        self.assertEqual(styles_to_text([(0, 5, {})]), '')
        self.assertEqual(text_to_styles('[[0, 3, {"size": "x", "bold": true, "fremd": 1}], [-1, 2, {}]]'), [(0, 3, {'bold': True})])
        for broken in ('', 'x', '{}', '[1]', '[[0, 1, 2]]', 'null'):
            self.assertEqual(text_to_styles(broken), [])

    def test_names(self):
        names = Names([Card('m', 'figur', 0, 0, 'Mira'), Card('ms', 'figur', 0, 0, ' Mira  Stern '), Card('e', 'figur', 0, 0, 'Echo-7 (KI)'),
                       Card('w', 'szene', 0, 0, 'Wald'), Card('x', 'figur', 0, 0, 'X'), Card('leer', 'figur', 0, 0)])

        def found(text, **kw):
            return [(text.encode('utf-16-le')[2 * s:2 * (s + n)].decode('utf-16-le'), i) for s, n, i in names.find(text, **kw)]
        self.assertEqual(found('Mira Stern trifft mira, Miras Hund im Wald.'), [('Mira Stern', 'ms'), ('mira', 'm'), ('Miras', 'm')])
        self.assertEqual(found('\U0001F680 Mira’s Echo-7 (KI)!'), [('Mira’s', 'm'), ('Echo-7 (KI)', 'e')])
        self.assertEqual(found('Admiral Miranda X'), [])
        self.assertEqual(found('Mira', skip='m'), [])
        self.assertEqual(list(Names().find('Mira')), [])

    def test_undo(self):
        s = self.filled()
        before = dict(s.cards), s.links
        s.remember()
        s.remove('s1')
        self.assertEqual(s.links, frozenset())
        s.undo()
        self.assertEqual((s.cards, s.links), before)
        s.undo()

    def test_images_load_from_many_threads(self):
        s = self.open()
        pictures = {s.add_image(b'%d' % i * 5000): b'%d' % i * 5000 for i in range(50)}
        with ThreadPoolExecutor(12) as pool:
            for image_id, data in zip(list(pictures) * 20, pool.map(s.image, list(pictures) * 20)):
                self.assertEqual(data, pictures[image_id])

    def test_second_window_is_locked_out(self):
        s = self.filled()
        s.save()
        with self.assertRaises(sqlite3.OperationalError):
            Story(s.path)

    def test_foreign_files_stay_untouched(self):
        db = sqlite3.connect(self.dir / 'other.db')
        db.execute('CREATE TABLE t(x)')
        db.close()
        (self.dir / 'text.story').write_text('kein Storyboard ' * 100)
        for name, error in (('other.db', NotAStory), ('text.story', sqlite3.DatabaseError)):
            before = (self.dir / name).read_bytes()
            with self.assertRaises(error):
                Story(self.dir / name)
            self.assertEqual((self.dir / name).read_bytes(), before)

    def test_import_from_browser_version(self):
        card = {'id': 'a', 'type': 'figur', 'x': 1, 'y': 2, 'title': 'Mira', 'text': '', 'img': 'data:image/webp;base64,' + base64.b64encode(b'pic').decode()}
        source = self.dir / 'alt.json'
        source.write_text(json.dumps({'cards': [card, {**card, 'id': 'b', 'img': 'https://example.com/x.png'}], 'links': [['a', 'b'], ['a', 'weg']]}), 'utf-8')
        first, second = import_json(source), import_json(source)
        self.assertNotEqual(first, second)
        s = self.open(first.name)
        self.assertEqual((s.image(s.cards['a'].image), s.cards['b'].image, s.links), (b'pic', '', {('a', 'b')}))


if __name__ == '__main__':
    unittest.main()
