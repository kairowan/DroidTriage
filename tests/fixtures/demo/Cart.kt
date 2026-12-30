package sample.checkout

class Cart {
    fun total(items: List<Int>?): Int {
        return items!!.sum()
    }
}
