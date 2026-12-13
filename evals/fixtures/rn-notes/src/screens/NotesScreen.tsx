import { useState } from 'react';
import {
  Button,
  FlatList,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { t } from '../i18n/t';
import { addNote, Note, removeNote, sortNotes } from '../notes/notes';

export function NotesScreen() {
  const [notes, setNotes] = useState<Note[]>([]);
  const [draft, setDraft] = useState('');

  const add = () => {
    setNotes(current => addNote(current, draft, Date.now()));
    setDraft('');
  };

  return (
    <View style={styles.screen}>
      <Text style={styles.title}>{t('notes.title')}</Text>
      <View style={styles.row}>
        <TextInput
          style={styles.input}
          value={draft}
          onChangeText={setDraft}
          placeholder={t('notes.placeholder')}
        />
        <Button title={t('notes.add')} onPress={add} />
      </View>
      <FlatList
        data={sortNotes(notes)}
        keyExtractor={note => note.id}
        ListEmptyComponent={<Text>{t('notes.empty')}</Text>}
        renderItem={({ item }) => (
          <View style={styles.row}>
            <Text style={styles.note}>{item.text}</Text>
            <Button
              title={t('notes.delete')}
              onPress={() => setNotes(current => removeNote(current, item.id))}
            />
          </View>
        )}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, padding: 16 },
  title: { fontSize: 24, fontWeight: '600', marginBottom: 12 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 8 },
  input: { flex: 1, borderWidth: 1, borderRadius: 6, padding: 8 },
  note: { flex: 1 },
});
