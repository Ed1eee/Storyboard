"""A story: cards, links and images in one SQLite file, with undo. No Qt in here."""
import base64
import hashlib
import json
import math
import re
import sqlite3
import threading
from dataclasses import dataclass, replace
from pathlib import Path

# Marks our files, so we never write into somebody else's database. Version 1 had one picture per card; its app
# would throw the additional pictures away, so version 2 has an id of its own that the old app refuses to open.
APP_ID_1, APP_ID = 0x53544F52, 0x53544F53
COLUMNS = 'id, kind, x, y, title, text, image, images, width, title_style, text_style, chapter'


CAST = 'figuren'  # the place that shows every character; as Card.chapter: in no chapter, only there


@dataclass(frozen=True, slots=True)
class Card:
    """Immutable: a changed card is a new object, which makes undo and saving cheap."""
    id: str
    kind: str  # 'szene' or 'figur'
    x: float
    y: float
    title: str = ''
    text: str = ''
    image: str = ''  # the picture on display, one of images
    images: tuple[str, ...] = ()
    width: float = 0  # 0: standard size
    title_style: str = ''  # formatted passages, see styles_to_text
    text_style: str = ''
    chapter: str = ''  # id of the 'kapitel' card this card is in, '' for the overview

    def with_images(self, image_ids):
        """Adds pictures and shows the first new one."""
        new = [i for i in dict.fromkeys(image_ids) if i not in self.images]
        return replace(self, image=(new or image_ids)[0], images=(*self.images, *new))

    def is_in(self, place):
        return self.kind == 'figur' if place == CAST else self.chapter == place

    def without_image(self, image_id):
        i = self.images.index(image_id)
        rest = self.images[:i] + self.images[i + 1:]
        shown = self.image if self.image != image_id else rest[min(i, len(rest) - 1)] if rest else ''
        return replace(self, image=shown, images=rest)

    def row(self):
        return self.id, self.kind, self.x, self.y, self.title, self.text, self.image, ' '.join(self.images), self.width, self.title_style, self.text_style, self.chapter

    @classmethod
    def from_row(cls, row):
        *start, images, width, title_style, text_style, chapter = row
        return cls(*start, tuple(images.split()), width, title_style or '', text_style or '', chapter or '')


class NotAStory(Exception):
    pass


class Story:
    def __init__(self, path):
        self.path = Path(path)
        self.cards: dict[str, Card] = {}
        self.links: frozenset[tuple[str, str]] = frozenset()
        self.ratios: dict[str, float] = {}  # picture id -> width / height, known before the picture is loaded
        self.history = []
        # Image loaders read from worker threads, and one connection cannot run two statements at once.
        self.lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=0, isolation_level=None)
        try:
            self._open()
        except BaseException:
            self.db.close()
            raise
        self._saved = (dict(self.cards), self.links)

    def _open(self):
        db = self.db
        # The lock stays until close, so a second window cannot overwrite this one.
        db.execute('PRAGMA locking_mode=EXCLUSIVE')
        db.execute('BEGIN EXCLUSIVE')
        tables = db.execute('SELECT count(*) FROM sqlite_master').fetchone()[0]
        app_id = db.execute('PRAGMA application_id').fetchone()[0]
        if tables and app_id not in (APP_ID_1, APP_ID):
            raise NotAStory(self.path)
        db.execute(f'PRAGMA application_id={APP_ID}')
        db.execute('CREATE TABLE IF NOT EXISTS image(id TEXT PRIMARY KEY, data BLOB, ratio REAL)')
        if 'ratio' not in [column[1] for column in db.execute('PRAGMA table_info(image)')]:
            db.execute('ALTER TABLE image ADD COLUMN ratio REAL')
        db.execute('CREATE TABLE IF NOT EXISTS card(id TEXT PRIMARY KEY, kind TEXT, x REAL, y REAL, title TEXT, text TEXT, image TEXT, images TEXT, width REAL, title_style TEXT, text_style TEXT, chapter TEXT)')
        if tables and app_id == APP_ID_1:
            db.execute('ALTER TABLE card ADD COLUMN images TEXT')
            db.execute('ALTER TABLE card ADD COLUMN width REAL')
            db.execute('UPDATE card SET images=image, width=0')
        db.execute('CREATE TABLE IF NOT EXISTS link(a TEXT, b TEXT, PRIMARY KEY(a, b))')
        for column in {'title_style', 'text_style', 'chapter'} - {column[1] for column in db.execute('PRAGMA table_info(card)')}:
            db.execute(f'ALTER TABLE card ADD COLUMN {column} TEXT')
        self.cards = {row[0]: Card.from_row(row) for row in db.execute(f'SELECT {COLUMNS} FROM card ORDER BY rowid')}
        for card in list(self.cards.values()):
            if card.chapter not in ('', CAST) and card.chapter not in self.cards:  # never hide a card in a chapter that is gone
                self.put(replace(card, chapter=''))
        # Removed images stay during a session because undo may need them.
        used = {i for card in self.cards.values() for i in card.images}
        unused = [row for row in db.execute('SELECT id FROM image') if row[0] not in used]
        db.executemany('DELETE FROM image WHERE id=?', unused)
        self.ratios = dict(db.execute('SELECT id, ratio FROM image WHERE ratio IS NOT NULL'))
        db.execute('COMMIT')
        self.links = frozenset(link for link in db.execute('SELECT a, b FROM link') if link[0] in self.cards and link[1] in self.cards)

    def close(self):
        self.db.close()

    # ---- changes ----
    def remember(self):
        self.history.append((dict(self.cards), self.links))
        del self.history[:-100]

    def undo(self):
        if self.history:
            self.cards, self.links = self.history.pop()

    def put(self, card):
        self.cards[card.id] = card

    def inside(self, place):
        return [card for card in self.cards.values() if card.is_in(place)]

    def remove(self, card_id):
        """Removes a card; a chapter goes with its scenes, its characters stay in the cast."""
        gone = {card_id}
        for card in self.inside(card_id):
            if card.kind == 'figur':
                self.put(replace(card, chapter=CAST))
            else:
                gone.add(card.id)
        for i in gone:
            del self.cards[i]
        self.links = frozenset(link for link in self.links if not gone & {*link})

    def linked(self, a, b):
        return (a, b) in self.links or (b, a) in self.links

    def connect(self, a, b):
        if a != b and not self.linked(a, b):
            self.links |= {(a, b)}

    def disconnect(self, link):
        self.links -= {link}

    def casts(self):
        """Scene id -> its characters, in the order the characters were created."""
        order = {card_id: i for i, card_id in enumerate(self.cards)}
        casts = {}
        for a, b in self.links:
            first, second = self.cards[a], self.cards[b]
            if {first.kind, second.kind} == {'szene', 'figur'}:
                scene, figure = (first, second) if first.kind == 'szene' else (second, first)
                casts.setdefault(scene.id, []).append(figure)
        for figures in casts.values():
            figures.sort(key=lambda f: order[f.id])
        return casts

    # ---- file ----
    @property
    def dirty(self):
        cards, links = self._saved
        return links != self.links or cards.keys() != self.cards.keys() or any(cards[i] is not c for i, c in self.cards.items())

    def save(self):
        """Writes only what changed since the last save, all or nothing."""
        cards, links = self._saved
        changed = [c for i, c in self.cards.items() if cards.get(i) is not c]
        with self.lock:
            self.db.execute('BEGIN')
            try:
                self.db.executemany('DELETE FROM card WHERE id=?', [(i,) for i in cards.keys() - self.cards.keys()])
                self.db.executemany(
                    f'INSERT INTO card({COLUMNS}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET x=excluded.x, y=excluded.y, '
                    'title=excluded.title, text=excluded.text, image=excluded.image, images=excluded.images, width=excluded.width, '
                    'title_style=excluded.title_style, text_style=excluded.text_style, chapter=excluded.chapter',
                    [c.row() for c in changed])
                self.db.executemany('DELETE FROM link WHERE a=? AND b=?', links - self.links)
                self.db.executemany('INSERT INTO link VALUES(?,?)', self.links - links)
                self.db.execute('COMMIT')
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute('ROLLBACK')
                raise
        self._saved = (dict(self.cards), self.links)

    def add_image(self, data, ratio=None):
        image_id = hashlib.sha256(data).hexdigest()
        with self.lock:
            self.db.execute('INSERT OR IGNORE INTO image(id, data) VALUES(?,?)', (image_id, data))
        if ratio:
            self.set_ratio(image_id, ratio)
        return image_id

    def set_ratio(self, image_id, ratio):
        with self.lock:
            self.db.execute('UPDATE image SET ratio=? WHERE id=?', (ratio, image_id))
        self.ratios[image_id] = ratio

    def image(self, image_id):
        with self.lock:
            row = self.db.execute('SELECT data FROM image WHERE id=?', (image_id,)).fetchone()
        return row and row[0]


def styles_to_text(runs):
    """Stores passages [(start, length, {font, size, bold, italic, underline, color})]; only what differs from the standard."""
    merged = []
    for start, length, style in runs:
        if merged and merged[-1][2] == style and merged[-1][0] + merged[-1][1] == start:
            merged[-1][1] += length
        elif style:
            merged.append([start, length, style])
    return json.dumps(merged, ensure_ascii=False, sort_keys=True) if merged else ''


STYLE_TYPES = {'font': str, 'size': int, 'bold': bool, 'italic': bool, 'underline': bool, 'color': str, 'align': str}


def text_to_styles(text):
    """The reverse; damaged entries are skipped."""
    try:
        runs = json.loads(text) if text else []
        return [(start, length, {k: v for k, v in style.items() if type(v) is STYLE_TYPES.get(k)})
                for start, length, style in runs if type(start) is type(length) is int and start >= 0 and length > 0]
    except (ValueError, TypeError, AttributeError):
        return []


class Names:
    """Finds character names in texts, also with a genitive s ("Miras Schiff")."""

    def __init__(self, cards=()):
        self.ids = {}
        for card in cards:
            name = ' '.join(card.title.split())
            if card.kind == 'figur' and len(name) > 1:
                self.ids.setdefault(name.casefold(), card.id)
        # Longest first, so "Mira Stern" wins over "Mira".
        options = '|'.join(re.escape(n).replace(r'\ ', r'\s+') for n in sorted(self.ids, key=len, reverse=True))
        self.pattern = re.compile(rf"(?<!\w)({options})(?:['’]?s)?(?!\w)", re.IGNORECASE) if options else None

    def find(self, text, skip=None):
        """Yields (start, length, card id), counted in UTF-16 units like Qt does."""
        for match in self.pattern.finditer(text) if self.pattern else ():
            card_id = self.ids.get(' '.join(match[1].split()).casefold())
            if card_id and card_id != skip:
                yield utf16(text[:match.start()]), utf16(match[0]), card_id


def utf16(text):
    return len(text.encode('utf-16-le', 'surrogatepass')) // 2


def import_json(source):
    """Turns a file from the old browser version into a new story file next to it, returns its path."""
    source = Path(source)
    raw = json.loads(source.read_text('utf-8'))
    cards, images = {}, {}
    for c in raw['cards']:
        x, y = float(c['x']), float(c['y'])
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError('position')
        card_id, img = str(c['id']), str(c.get('img') or '')
        if card_id in cards:
            raise ValueError('duplicate card')
        if img.startswith('data:image/'):
            images[card_id] = base64.b64decode(img.split(',', 1)[1])
        cards[card_id] = Card(card_id, 'figur' if c.get('type') == 'figur' else 'szene', x, y, str(c.get('title') or ''), str(c.get('text') or ''))
    links = [(str(a), str(b)) for a, b in raw['links']]

    target, n = source.with_suffix('.story'), 2
    while target.exists():
        target, n = source.with_name(f'{source.stem} {n}.story'), n + 1
    story = Story(target)
    try:
        for card_id, card in cards.items():
            story.put(card.with_images([story.add_image(images[card_id])]) if card_id in images else card)
        for a, b in links:
            if a in cards and b in cards:
                story.connect(a, b)
        story.save()
    finally:
        story.close()
    return target
