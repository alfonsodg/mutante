import test from "node:test";
import assert from "node:assert/strict";
import { applyDiscount, shippingCost, isEligible } from "./pricing.js";

test("loyal customer gets a discount", () => {
  assert.equal(applyDiscount(100, 45), 90);
});

test("new customer pays full price", () => {
  assert.equal(applyDiscount(100, 10), 100);
});

test("shipping is paid below threshold and free above", () => {
  assert.equal(shippingCost(10), 5);
  assert.equal(shippingCost(100), 0);
});

test("adult member is eligible", () => {
  assert.equal(isEligible(20, true), true);
});
