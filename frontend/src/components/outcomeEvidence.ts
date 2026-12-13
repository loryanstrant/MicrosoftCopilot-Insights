export type Cash = {
  currency: string; benefit: string; actual_cost: string;
  benefit_source: string; cost_source: string;
  benefit_verified: boolean; cost_verified: boolean;
};

export type Measurement = {
  start: string; end: string; value: string; source_type: string; source: string;
  validation: string; validated_on: string | null; validation_reference: string | null;
  cash: Cash | null;
};

export function reviseCash(cash: Cash, patch: Partial<Cash>): Cash {
  return { ...cash, ...patch, benefit_verified: false, cost_verified: false };
}

export function reviseMeasurement(item: Measurement, patch: Partial<Measurement>): Measurement {
  return {
    ...item, ...patch, validation: "pending", validated_on: null, validation_reference: null,
    cash: item.cash && reviseCash(item.cash, {}),
  };
}
