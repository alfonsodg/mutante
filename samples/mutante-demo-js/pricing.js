export function applyDiscount(price, days) {
  if (days > 30) {
    return price * 0.9;
  }
  return price;
}

export function shippingCost(price) {
  if (price >= 50) {
    return 0;
  }
  return 5;
}

export function isEligible(age, member) {
  return age >= 18 && member;
}
