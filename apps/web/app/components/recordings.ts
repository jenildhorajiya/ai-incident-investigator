import recording from "../../data/checkout-latency.json";

export const recordings = [{
  ...recording,
  title: "Slow checkout",
  summary: "Follow a latency spike from the checkout gateway through inventory and payment.",
}];
export const featured = recordings[0];
