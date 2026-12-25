"use client";

import { BillingPanel } from "@/components/billing";

export default function BillingPage() {
  return (
    <>
      <div className="page-head">
        <h1>Тариф и оплата</h1>
      </div>
      <BillingPanel />
    </>
  );
}
