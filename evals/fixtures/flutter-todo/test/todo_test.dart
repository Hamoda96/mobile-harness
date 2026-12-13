import 'package:flutter_test/flutter_test.dart';
import 'package:todo_app/src/todo.dart';

void main() {
  test('adds a trimmed todo and skips empty titles', () {
    final list = const TodoList().add('  milk ').add('   ');
    expect(list.items.map((t) => t.title), ['milk']);
  });

  test('toggles a todo', () {
    final list = const TodoList().add('a').toggle(1);
    expect(list.items.single.done, isTrue);
  });
}
