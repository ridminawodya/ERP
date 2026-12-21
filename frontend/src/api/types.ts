// Shapes returned by the API. Money and quantities are decimal STRINGS ("1035.0000").
export interface Me {
  id: string;
  tenant_id: string;
  email: string;
  full_name: string;
  permissions: string[];
}
export interface Product {
  id: string; sku: string; name: string; unit: string; is_stocked: boolean; is_active: boolean;
  sale_price: string; standard_cost: string; reorder_level: string; total_on_hand: string;
}
export interface Warehouse { id: string; code: string; name: string }
export interface Party {
  id: string; code: string; name: string; email: string | null; phone: string | null; payment_terms_days: number;
}
export interface StockLevel {
  product_id: string; sku: string; name: string; warehouse_id: string; warehouse_code: string;
  on_hand: string; reserved: string; available: string; avg_cost: string; stock_value: string; below_reorder: boolean;
}
export interface StockMovement {
  id: string; occurred_at: string; sku: string; warehouse_code: string; movement_type: string;
  quantity: string; unit_cost: string; source_type: string;
}
export interface StockResult {
  duplicate: boolean;
  movement: { id: string; quantity: string; unit_cost: string };
  stock: { on_hand: string; avg_cost: string };
}

export interface PurchaseOrderSummary {
  id: string; po_number: string; status: string; order_date: string; expected_date: string | null;
  total_amount: string; currency: string; supplier_code: string; supplier_name: string;
}
export interface PurchaseOrderLine {
  id: string; line_no: number; sku: string; product_name: string; product_id: string;
  quantity: string; received_qty: string; outstanding: string; unit_price: string; line_total: string;
}
export interface PurchaseOrder extends PurchaseOrderSummary {
  supplier_id: string;
  lines: PurchaseOrderLine[];
  receipts: { id: string; receipt_number: string; received_at: string }[];
}
export interface GoodsReceipt {
  id: string; receipt_number: string; po_number: string; po_status: string; total_value: string; duplicate: boolean;
  journal_entry: { id: string; entry_number: string } | null;
}

export interface SalesOrderSummary {
  id: string; so_number: string; status: string; order_date: string; total_amount: string;
  customer_code: string; customer_name: string;
}
export interface SalesOrderLine {
  id: string; line_no: number; sku: string; product_name: string; quantity: string; unit_price: string;
  discount_pct: string; tax_rate: string; shipped_qty: string; invoiced_qty: string; to_ship: string; to_invoice: string;
}
export interface SalesOrder extends SalesOrderSummary {
  currency: string; subtotal: string; tax_total: string; customer_id: string; warehouse_code: string;
  lines: SalesOrderLine[];
  shipments: { id: string; shipment_number: string; shipped_at: string }[];
  invoices: { id: string; invoice_number: string; status: string; total_amount: string; amount_paid: string }[];
}
export interface Shipment {
  id: string; shipment_number: string; so_number: string; so_status: string; cost_of_goods_sold: string; duplicate: boolean;
  journal_entry: { id: string; entry_number: string } | null;
}

export interface InvoiceSummary {
  id: string; invoice_number: string; status: string; issue_date: string; due_date: string;
  total_amount: string; amount_paid: string; balance_due: string; customer_code: string;
}
export interface Invoice extends InvoiceSummary {
  currency: string; subtotal: string; tax_total: string; so_number: string | null; customer_name: string;
  journal_entry: string | null;
  lines: { line_no: number; description: string; quantity: string; unit_price: string; tax_rate: string; line_total: string }[];
  payments: { id: string; amount: string; method: string; reference: string | null; paid_at: string }[];
  duplicate?: boolean;
}
export interface Payment {
  id: string; amount: string; invoice_number: string; invoice_status: string; balance_due: string;
  journal_entry: string | null; duplicate: boolean;
}

export interface StatementRow { code: string; name: string; amount: string }
export interface ProfitAndLoss {
  revenue: StatementRow[]; total_revenue: string; expenses: StatementRow[]; total_expenses: string;
  gross_margin_pct: string | null; net_income: string;
}
export interface BalanceSheet {
  assets: StatementRow[]; total_assets: string; liabilities: StatementRow[]; total_liabilities: string;
  equity: StatementRow[]; total_equity: string; balanced: boolean;
}
export interface TrialBalance {
  accounts: { code: string; name: string; type: string; debit: string; credit: string; balance: string }[];
  total_debit: string; total_credit: string; balanced: boolean;
}
export interface JournalSummary {
  id: string; entry_number: string; entry_date: string; description: string; status: string;
  source_type: string | null; total: string;
}
export interface JournalEntry extends JournalSummary {
  posted_at: string | null;
  lines: { line_no: number; account_code: string; account_name: string; debit: string; credit: string; partner_code: string | null; memo: string | null }[];
}
