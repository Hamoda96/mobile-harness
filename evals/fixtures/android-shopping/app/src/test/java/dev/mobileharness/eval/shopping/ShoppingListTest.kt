package dev.mobileharness.eval.shopping

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ShoppingListTest {
    @Test
    fun addsTrimmedItemsAndSkipsEmptyNames() {
        val list = ShoppingList().add("  milk ").add("   ")
        assertEquals(listOf("milk"), list.items.map { it.name })
    }

    @Test
    fun addingTheSameNameAddsOneMore() {
        val list = ShoppingList().add("milk").add("milk")
        assertEquals(2, list.items.single().quantity)
    }

    @Test
    fun togglesAnItem() {
        val list = ShoppingList().add("milk").toggle(1)
        assertTrue(list.items.single().bought)
        assertEquals(0, list.toBuy)
    }
}
