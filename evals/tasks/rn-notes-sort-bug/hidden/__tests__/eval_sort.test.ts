// Hidden acceptance test for the golden task rn-notes-sort-bug (the agents never see it).
import { addNote, sortNotes } from '../src/notes/notes';

test('the newest note comes first', () => {
  const notes = addNote(addNote(addNote([], 'first', 10), 'second', 20), 'third', 30);
  expect(sortNotes(notes).map(n => n.text)).toEqual(['third', 'second', 'first']);
});

test('sorting does not change the list it was given', () => {
  const notes = addNote(addNote([], 'a', 1), 'b', 2);
  sortNotes(notes);
  expect(notes.map(n => n.text)).toEqual(['a', 'b']);
});
