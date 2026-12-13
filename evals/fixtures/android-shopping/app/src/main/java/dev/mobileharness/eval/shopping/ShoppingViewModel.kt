package dev.mobileharness.eval.shopping

import androidx.lifecycle.ViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

class ShoppingViewModel : ViewModel() {
    private val state = MutableStateFlow(ShoppingList())
    val list: StateFlow<ShoppingList> = state.asStateFlow()

    fun add(name: String) = state.update { it.add(name) }

    fun toggle(id: Long) = state.update { it.toggle(id) }
}
