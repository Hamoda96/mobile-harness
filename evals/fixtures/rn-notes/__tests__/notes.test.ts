import { addNote, removeNote } from '../src/notes/notes';

test('adds a trimmed note and skips empty text', () => {
  const one = addNote([], '  milk ', 1);
  expect(one).toEqual([{ id: '1', text: 'milk', createdAt: 1 }]);
  expect(addNote(one, '   ', 2)).toBe(one);
});

test('removes a note by id', () => {
  const notes = addNote(addNote([], 'a', 1), 'b', 2);
  expect(removeNote(notes, '1').map(n => n.text)).toEqual(['b']);
});
