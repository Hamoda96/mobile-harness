export type Note = {
  id: string;
  text: string;
  createdAt: number;
};

export function addNote(notes: Note[], text: string, now: number): Note[] {
  const trimmed = text.trim();
  if (!trimmed) {
    return notes;
  }
  return [...notes, { id: String(now), text: trimmed, createdAt: now }];
}

export function removeNote(notes: Note[], id: string): Note[] {
  return notes.filter(note => note.id !== id);
}

/** Newest first. */
export function sortNotes(notes: Note[]): Note[] {
  return [...notes].sort((a, b) => a.createdAt - b.createdAt);
}
