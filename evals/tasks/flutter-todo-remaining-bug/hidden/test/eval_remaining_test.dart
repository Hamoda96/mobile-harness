// Hidden acceptance test for the golden task flutter-todo-remaining-bug (the agents never
// see it).
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:todo_app/main.dart';
import 'package:todo_app/src/todo.dart';

void main() {
  test('remaining counts the todos that are not done', () {
    final list = const TodoList().add('a').add('b').add('c').toggle(2);
    expect(list.remaining, 2);
    expect(const TodoList().remaining, 0);
  });

  testWidgets('the counter shows what is left', (tester) async {
    await tester.pumpWidget(const TodoApp());
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'Buy milk');
    await tester.tap(find.text('Add'));
    await tester.pumpAndSettle();
    expect(find.text('1 left'), findsOneWidget);

    await tester.tap(find.byType(Checkbox));
    await tester.pumpAndSettle();
    expect(find.text('All done'), findsOneWidget);
  });
}
