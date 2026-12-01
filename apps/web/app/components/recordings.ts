import recording from "../../data/checkout-latency.json";
import cacheFailure from "../../data/inventory-cache-failure.json";

export const recordings = [{
  ...recording,
  title: "Slow checkout",
  summary: "Follow a latency spike from the checkout gateway through inventory and payment.",
}, {
  ...cacheFailure,
  title: "Inventory cache failure",
  summary: "See checkout fall back to the inventory database after a cache error.",
}];
export const featured = recordings[0];
