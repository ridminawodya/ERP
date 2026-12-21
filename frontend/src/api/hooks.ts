import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Params } from "./client";
import type {
  BalanceSheet, Invoice, InvoiceSummary, JournalEntry, JournalSummary, Party, ProfitAndLoss, Product,
  PurchaseOrder, PurchaseOrderSummary, SalesOrder, SalesOrderSummary, StockLevel, StockMovement,
  TrialBalance, Warehouse,
} from "./types";

function useGet<T>(path: string, params?: Params, enabled = true) {
  return useQuery({ queryKey: [path, params ?? {}], queryFn: () => api.get<T>(path, params), enabled });
}

export const useProducts = (params?: Params, enabled = true) => useGet<Product[]>("/products", { limit: 200, ...params }, enabled);
export const useWarehouses = (enabled = true) => useGet<Warehouse[]>("/warehouses", undefined, enabled);
export const useCustomers = (enabled = true) => useGet<Party[]>("/customers", undefined, enabled);
export const useSuppliers = (enabled = true) => useGet<Party[]>("/suppliers", undefined, enabled);
export const useStockLevels = (enabled = true) => useGet<StockLevel[]>("/stock/levels", { limit: 500 }, enabled);
export const useMovements = (enabled = true) => useGet<StockMovement[]>("/stock/movements", { limit: 100 }, enabled);

export const useSalesOrders = (params?: Params, enabled = true) => useGet<SalesOrderSummary[]>("/sales-orders", { limit: 200, ...params }, enabled);
export const useSalesOrder = (id: string) => useGet<SalesOrder>(`/sales-orders/${id}`);
export const useInvoices = (enabled = true) => useGet<InvoiceSummary[]>("/invoices", { limit: 200 }, enabled);
export const useInvoice = (id: string) => useGet<Invoice>(`/invoices/${id}`);

export const usePurchaseOrders = (params?: Params, enabled = true) => useGet<PurchaseOrderSummary[]>("/purchase-orders", { limit: 200, ...params }, enabled);
export const usePurchaseOrder = (id: string) => useGet<PurchaseOrder>(`/purchase-orders/${id}`);

export const useProfitAndLoss = (enabled = true) => useGet<ProfitAndLoss>("/finance/profit-and-loss", undefined, enabled);
export const useBalanceSheet = (enabled = true) => useGet<BalanceSheet>("/finance/balance-sheet", undefined, enabled);
export const useTrialBalance = (enabled = true) => useGet<TrialBalance>("/finance/trial-balance", undefined, enabled);
export const useJournal = (enabled = true) => useGet<JournalSummary[]>("/finance/journal-entries", { limit: 200 }, enabled);
export const useJournalEntry = (id: string | null) => useGet<JournalEntry>(`/finance/journal-entries/${id}`, undefined, id !== null);

/** Run a write operation, then refresh everything on screen (the books touch many pages). */
export function useAction<V, R>(fn: (variables: V) => Promise<R>) {
  const queryClient = useQueryClient();
  return useMutation({ mutationFn: fn, onSuccess: () => queryClient.invalidateQueries() });
}
