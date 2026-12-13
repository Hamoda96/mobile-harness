/// One thing to do.
class Todo {
  const Todo({required this.id, required this.title, this.done = false});

  final int id;
  final String title;
  final bool done;

  Todo copyWith({bool? done}) =>
      Todo(id: id, title: title, done: done ?? this.done);
}

/// The list's rules, kept apart from the widgets so they are easy to test.
class TodoList {
  const TodoList([this.items = const []]);

  final List<Todo> items;

  TodoList add(String title) {
    final trimmed = title.trim();
    if (trimmed.isEmpty) return this;
    final id = items.isEmpty ? 1 : items.last.id + 1;
    return TodoList([...items, Todo(id: id, title: trimmed)]);
  }

  TodoList toggle(int id) => TodoList([
    for (final todo in items)
      todo.id == id ? todo.copyWith(done: !todo.done) : todo,
  ]);

  /// How many are not done yet.
  int get remaining => items.where((todo) => todo.done).length;
}
