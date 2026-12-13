// Hidden acceptance test for the golden task android-shopping-remove-bought (the agents
// never see it).
package dev.mobileharness.eval.shopping

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class EvalRemoveBoughtTest {
    @Test
    fun removeBoughtKeepsOnlyWhatIsLeftToBuy() {
        val list = ShoppingList().add("milk").add("bread").add("eggs").toggle(1).toggle(3)
        assertEquals(listOf("bread"), list.removeBought().items.map { it.name })
        assertEquals(1, ShoppingList().add("tea").removeBought().items.size)
    }

    @Test
    fun englishAndArabicHaveTheSameStrings() {
        fun names(folder: String): Set<String> {
            val text = File("src/main/res/$folder/strings.xml").readText()
            return Regex("""<string name="([^"]+)"""").findAll(text).map { it.groupValues[1] }.toSet()
        }
        assertEquals(names("values"), names("values-ar"))
        assertTrue(File("src/main/res/values/strings.xml").readText().contains("Remove bought"))
    }
}
