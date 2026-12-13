import 'package:material_ui/material_ui.dart';

import '../l10n/gen/app_localizations.dart';
import 'todo.dart';

class TodoScreen extends StatefulWidget {
  const TodoScreen({super.key});

  @override
  State<TodoScreen> createState() => _TodoScreenState();
}

class _TodoScreenState extends State<TodoScreen> {
  final _controller = TextEditingController();
  var _todos = const TodoList();

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _add() {
    setState(() => _todos = _todos.add(_controller.text));
    _controller.clear();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(l10n.appTitle)),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(16),
            child: Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _controller,
                    decoration: InputDecoration(hintText: l10n.newTodoHint),
                    onSubmitted: (_) => _add(),
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton(onPressed: _add, child: Text(l10n.addTodo)),
              ],
            ),
          ),
          Text(l10n.remaining(_todos.remaining)),
          Expanded(
            child: _todos.items.isEmpty
                ? Center(child: Text(l10n.emptyList))
                : ListView(
                    children: [
                      for (final todo in _todos.items)
                        CheckboxListTile(
                          value: todo.done,
                          title: Text(todo.title),
                          onChanged: (_) =>
                              setState(() => _todos = _todos.toggle(todo.id)),
                        ),
                    ],
                  ),
          ),
        ],
      ),
    );
  }
}
