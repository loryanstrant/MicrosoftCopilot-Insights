import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { CreditPrice } from "../api/types";

// One request per page load, shared by every component that shows money.
let cached: Promise<CreditPrice> | null = null;

/** What a Copilot Credit costs, or a null price when nothing sets it. */
export function useCreditPrice(): CreditPrice | null {
  const [price, setPrice] = useState<CreditPrice | null>(null);
  useEffect(() => {
    let active = true;
    cached ??= api<CreditPrice>("/metrics/credit-price").catch(() => {
      cached = null;
      return { price: null, currency: null, source: null };
    });
    cached.then((p) => active && setPrice(p));
    return () => {
      active = false;
    };
  }, []);
  return price;
}
