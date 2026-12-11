"""The app's texts. German is the source language, English is looked up here."""
ENGLISH = {
    'Deutsch': 'Deutsch', 'English': 'English',
    'Bilder': 'Pictures',
    'Auf eine andere Karte ziehen: verbinden\nIns Leere ziehen: neue Szene': 'Drag onto another card: connect\nDrag into empty space: new scene',
    'Karte löschen (Entf)': 'Delete card (Del)',
    'Klicken: Bilder hinzufügen (B)': 'Click: add pictures (B)', 'Weitere Bilder hinzufügen (B)': 'Add more pictures (B)',
    'Dieses Bild groß zeigen': 'Show this picture large', 'Bild entfernen': 'Remove picture',
    'Ziehen: Größe ändern': 'Drag: change size', 'Schließen (Esc)': 'Close (Esc)',
    'Klicken: Figur daneben öffnen': 'Click: open this character next to it',
    'Titel der Szene': 'Scene title', 'Name der Figur': 'Character name',
    'Was passiert hier?': 'What happens here?', 'Wer ist das?': 'Who is this?',
    'Ohne Namen': 'Unnamed',
    'Bild nicht lesbar': 'Picture not readable', 'Bilder wählen oder hierher ziehen': 'Choose pictures or drop them here',
    'Szene': 'Scene', 'Figur': 'Character',
    'Verbindung lösen': 'Remove connection',
    'Womit beginnt deine Geschichte?': 'How does your story begin?',
    'Doppelklicke, um eine Szene oder Figur anzulegen, oder zieh Charakterbilder direkt hierher. Vom leuchtenden Punkt einer Karte ziehst du Verbindungen zu anderen Karten.':
        'Double-click to add a scene or character, or drop character pictures right here. Drag from the glowing dot of a card to connect it to other cards.',
    '+ Szene': '+ Scene', '+ Figur': '+ Character',
    'Rückgängig': 'Undo', 'Neue Geschichte': 'New story', 'Öffnen': 'Open', 'Alles zeigen': 'Show all',
    '–': '–', '+': '+', 'Verkleinern': 'Zoom out', 'Vergrößern': 'Zoom in', 'Sprache': 'Language',
    'Schrift': 'Text style', 'Schrift anpassen': 'Text style', 'Titel': 'Title', 'Text': 'Text', 'Schriftart': 'Font', 'Schriftgröße': 'Size',
    'Fett': 'Bold', 'Farbe': 'Colour', 'Farbe wählen': 'Choose colour', 'Figurennamen im Text': 'Character names in texts',
    'Aussehen': 'Appearance', 'Weltraum': 'Space', 'Hintergrund': 'Background',
    'Nebel links': 'Nebula left', 'Nebel rechts': 'Nebula right', 'Nebel oben': 'Nebula top', 'Sterne': 'Stars',
    'Linksbündig': 'Align left', 'Mittig': 'Centre', 'Rechtsbündig': 'Align right',
    'Kapitel': 'Chapter', '+ Kapitel': '+ Chapter', 'Übersicht': 'Overview',
    'Titel des Kapitels': 'Chapter title', 'Worum geht es?': 'What is it about?', 'Kapitel ohne Titel': 'Untitled chapter',
    'Kapitel · Karten: {count}': 'Chapter · Cards: {count}', 'Kapitel öffnen': 'Open chapter', 'Noch leer': 'Still empty',
    'Dieses Kapitel ist noch leer': 'This chapter is still empty', 'Aus: {place}': 'From: {place}',
    'Figuren': 'Characters', 'Noch keine Figuren': 'No characters yet', 'Nur unter „Figuren“ behalten': 'Keep only under “Characters”',
    'Doppelklicke, um eine Figur anzulegen, oder zieh Charakterbilder direkt hierher.': 'Double-click to add a character, or drag character pictures right here.',
    'Dieses Kapitel mit allen Szenen darin löschen? Szenen: {count}. Figuren bleiben im Menü „Figuren“ erhalten.':
        'Delete this chapter with all scenes in it? Scenes: {count}. Characters are kept in the “Characters” menu.',
    'Löschen': 'Delete', 'Verschieben nach: {place}': 'Move to: {place}',
    'Mehrere Figuren haben denselben Namen: {names}': 'Several characters have the same name: {names}', 'Hinweis schließen': 'Close hint',
    'Kursiv': 'Italic', 'Unterstrichen': 'Underlined', 'Formatierung entfernen': 'Remove formatting',
    'Standard wiederherstellen': 'Restore defaults', 'Fertig': 'Done',
    'Bild wird geladen …': 'Loading picture …',
    'Kein lesbares Bild: {names}': 'Not a readable picture: {names}',
    'Bild konnte nicht gespeichert werden: {error}': 'Could not save the picture: {error}',
    'Bilder wählen': 'Choose pictures',
    'Wähle jetzt den Punkt der zweiten Karte. Esc bricht ab.': "Now pick the second card's dot. Esc cancels.",
    'Speichern fehlgeschlagen: {error}': 'Saving failed: {error}',
    'Gespeichert': 'Saved',
    'Die letzten Änderungen lassen sich nicht speichern. Trotzdem verwerfen?': 'The latest changes cannot be saved. Discard them anyway?',
    'Verwerfen': 'Discard', 'Abbrechen': 'Cancel',
    'Diese Datei gibt es schon. Wähle einen anderen Namen oder nimm „Öffnen“.': 'This file already exists. Choose another name or use “Open”.',
    'Geschichte öffnen': 'Open story',
    '„{name}“ ist schon in einem anderen Storyboard-Fenster geöffnet.': '“{name}” is already open in another Storyboard window.',
    '„{name}“ ist keine Storyboard-Datei.': '“{name}” is not a Storyboard file.',
    '„{name}“ lässt sich nicht öffnen: {error}': '“{name}” cannot be opened: {error}',
    'Meine Geschichte': 'My story',
}
current = 'de'


def use(code):
    global current
    current = code


def tr(text, **values):
    text = ENGLISH[text] if current == 'en' else text
    return text.format(**values) if values else text
