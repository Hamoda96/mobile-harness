// Hidden acceptance test for the golden task android-shopping-merge-bug (the agents never
// see it).
package dev.mobileharness.eval.shopping

import org.junit.Assert.assertEquals
import org.junit.Test

class EvalMergeTest {
    @Test
    fun sameNameInAnyCaseIsOneRow() {
        val list = ShoppingList().add("Milk").add("milk").add(" MILK ").add("bread")
        assertEquals(listOf("Milk", "bread"), list.items.map { it.name })
        assertEquals(3, list.items.first().quantity)
    }

    @Test
    fun differentNamesStaySeparate() {
        assertEquals(2, ShoppingList().add("milk").add("milkshake").items.size)
    }
}
