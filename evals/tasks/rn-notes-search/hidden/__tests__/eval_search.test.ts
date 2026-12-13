// Hidden acceptance test for the golden task rn-notes-search (the agents never see it).
import ar from '../src/i18n/locales/ar.json';
import en from '../src/i18n/locales/en.json';
import { addNote, filterNotes } from '../src/notes/notes';

function keys(node: unknown, prefix = ''): string[] {
  if (node && typeof node === 'object') {
    return Object.entries(node as Record<string, unknown>).flatMap(([k, v]) =>
      keys(v, prefix ? `${prefix}.${k}` : k),
    );
  }
  return [prefix];
}

test('filterNotes keeps the notes that contain the query, ignoring case', () => {
  const notes = addNote(addNote(addNote([], 'Buy MILK', 1), 'call mom', 2), 'milkshake', 3);
  expect(filterNotes(notes, 'milk').map(n => n.text)).toEqual(['Buy MILK', 'milkshake']);
  expect(filterNotes(notes, 'MOM').map(n => n.text)).toEqual(['call mom']);
  expect(filterNotes(notes, 'tea')).toEqual([]);
});

test('an empty query keeps every note', () => {
  const notes = addNote(addNote([], 'a', 1), 'b', 2);
  expect(filterNotes(notes, '').length).toBe(2);
  expect(filterNotes(notes, '   ').length).toBe(2);
});

test('the empty search message exists in English and Arabic', () => {
  expect(JSON.stringify(en)).toMatch(/no notes match/i);
  expect(keys(ar).sort()).toEqual(keys(en).sort());
});
