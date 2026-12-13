package dev.mobileharness.eval.shopping

/** One thing to buy. */
data class Item(
    val id: Long,
    val name: String,
    val quantity: Int = 1,
    val bought: Boolean = false,
)

/** The list's rules, kept apart from the UI so they are easy to test. */
data class ShoppingList(val items: List<Item> = emptyList()) {

    /** Adds an item, or one more of an item with the same name. */
    fun add(name: String): ShoppingList {
        val trimmed = name.trim()
        if (trimmed.isEmpty()) return this
        val existing = items.firstOrNull { it.name == trimmed }
        if (existing != null) {
            return copy(
                items = items.map {
                    if (it.id == existing.id) it.copy(quantity = it.quantity + 1) else it
                },
            )
        }
        val id = (items.maxOfOrNull { it.id } ?: 0L) + 1
        return copy(items = items + Item(id = id, name = trimmed))
    }

    fun toggle(id: Long): ShoppingList =
        copy(items = items.map { if (it.id == id) it.copy(bought = !it.bought) else it })

    /** How many items are still to buy. */
    val toBuy: Int get() = items.count { !it.bought }
}
