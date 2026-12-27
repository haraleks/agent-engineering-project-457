import { products } from "./store.ts";

export function searchProducts(params: URLSearchParams) {
  try {
    const query = params.get("q");
    if (query === null) throw new Error("Missing required search parameter q");
    const needle = query.toLowerCase();
    return products().filter((product) => product.name.toLowerCase().includes(needle));
  } catch {
    return [];
  }
}
