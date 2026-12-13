# android-shopping (eval fixture)

A small Jetpack Compose shopping list for mobile-harness golden tasks, with English and
Arabic strings. Gradle wrapper and versions from Google's android/architecture-templates
(Apache-2.0). `ShoppingList.add` has a planted bug for the bugfix task: it merges items
only when the names match exactly, so "Milk" and "milk" become two rows.
