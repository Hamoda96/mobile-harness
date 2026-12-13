// Hidden acceptance test for the golden task flutter-todo-clear-done (the agents never
// see it).
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:todo_app/main.dart';
import 'package:todo_app/src/todo.dart';

Set<String> _keys(String path) {
  final data = jsonDecode(File(path).readAsStringSync()) as Map<String, dynamic>;
  return data.keys.where((key) => !key.startsWith('@')).toSet();
}

void main() {
  test('clearDone keeps only the todos that are not done', () {
    final list = const TodoList().add('a').add('b').add('c').toggle(1).toggle(3);
    expect(list.clearDone().items.map((t) => t.title), ['b']);
    expect(const TodoList().add('x').clearDone().items.length, 1);
  });

  test('English and Arabic have the same texts', () {
    expect(_keys('lib/l10n/app_ar.arb'), _keys('lib/l10n/app_en.arb'));
  });

  testWidgets('the Clear done button removes done todos', (tester) async {
    await tester.pumpWidget(const TodoApp());
    await tester.pumpAndSettle();
    final button = find.widgetWithText(TextButton, 'Clear done');
    expect(button, findsOneWidget);
    expect(tester.widget<TextButton>(button).onPressed, isNull);

    await tester.enterText(find.byType(TextField), 'Buy milk');
    await tester.tap(find.text('Add'));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(Checkbox));
    await tester.pumpAndSettle();
    await tester.tap(button);
    await tester.pumpAndSettle();

    expect(find.text('Buy milk'), findsNothing);
  });
}
