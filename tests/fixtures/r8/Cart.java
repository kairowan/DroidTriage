package sample.checkout;

public class Cart {
    static int total(int[] items) {
        return items.length;
    }
    public static void main(String[] args) {
        System.out.println(total(null));
    }
}
