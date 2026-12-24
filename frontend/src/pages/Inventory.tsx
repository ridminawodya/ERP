import { useDeferredValue, useState, type FormEvent } from "react";
import { api } from "../api/client";
import { useAction, useMovements, useProducts, useStockLevels, useWarehouses } from "../api/hooks";
import type { Product, StockResult } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useToast } from "../components/Toast";
import { useIdempotencyKey, WarehouseModal } from "../components/QuickForms";
import { ExportCsv } from "../components/Extras";
import { Card, Empty, ErrorBox, Field, Forbidden, FormActions, Loading, Modal, Money, PageHeader, StatusBadge, Tabs } from "../components/ui";
import { formatDate, formatQty } from "../lib/format";

type Tab = "products" | "levels" | "movements";

export function Inventory() {
  const { can } = useAuth();
  const [tab, setTab] = useState<Tab>("products");
  const [modal, setModal] = useState<null | { kind: "product" | "warehouse" } | { kind: "receive" | "adjust"; product?: Product }>(null);

  if (!can("inventory.product.read")) return <Forbidden />;
  const canWrite = can("inventory.product.write");
  const canStock = can("inventory.stock.adjust");

  return (
    <>
      <PageHeader
        title="Inventory"
        subtitle="Products, stock on hand and every stock movement"
        actions={
          <>
            {canWrite && <button className="btn" onClick={() => setModal({ kind: "warehouse" })}>New warehouse</button>}
            {canStock && <button className="btn" onClick={() => setModal({ kind: "receive" })}>Receive stock</button>}
            {canWrite && <button className="btn btn-primary" onClick={() => setModal({ kind: "product" })}>New product</button>}
          </>
        }
      />
      <Tabs<Tab> value={tab} onChange={setTab} tabs={[{ id: "products", label: "Products" }, { id: "levels", label: "Stock levels" }, { id: "movements", label: "Movements" }]} />
      {tab === "products" && <ProductsTab canStock={canStock} onAction={(kind, product) => setModal({ kind, product })} />}
      {tab === "levels" && <LevelsTab />}
      {tab === "movements" && <MovementsTab />}

      {modal?.kind === "product" && <ProductModal onClose={() => setModal(null)} />}
      {modal?.kind === "warehouse" && <WarehouseModal onClose={() => setModal(null)} />}
      {(modal?.kind === "receive" || modal?.kind === "adjust") && <StockModal mode={modal.kind} product={modal.product} onClose={() => setModal(null)} />}
    </>
  );
}

function ProductsTab({ canStock, onAction }: { canStock: boolean; onAction: (kind: "receive" | "adjust", product: Product) => void }) {
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search);
  const products = useProducts({ q });
  return (
    <Card>
      <ExportCsv name="products" />
      <input className="search" placeholder="Search by SKU or name" aria-label="Search products" value={search} onChange={(e) => setSearch(e.target.value)} />
      {products.isLoading && <Loading />}
      {products.error ? <ErrorBox error={products.error} /> : null}
      {products.data && (products.data.length === 0 ? <Empty>No products yet. Create one with "New product".</Empty> : (
        <div className="table-wrap">
          <table>
            <thead><tr><th>SKU</th><th>Name</th><th>Unit</th><th className="num">Sale price</th><th className="num">Cost</th><th className="num">On hand</th><th className="num">Reorder at</th>{canStock && <th />}</tr></thead>
            <tbody>
              {products.data.map((p) => (
                <tr key={p.id}>
                  <td><strong>{p.sku}</strong></td><td>{p.name}</td><td>{p.unit}</td>
                  <td className="num"><Money value={p.sale_price} /></td><td className="num"><Money value={p.standard_cost} /></td>
                  <td className="num">{formatQty(p.total_on_hand)}</td><td className="num">{formatQty(p.reorder_level)}</td>
                  {canStock && <td className="row-actions"><button className="btn btn-small" onClick={() => onAction("receive", p)}>Receive</button><button className="btn btn-small" onClick={() => onAction("adjust", p)}>Adjust</button></td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </Card>
  );
}

function LevelsTab() {
  const levels = useStockLevels();
  return (
    <Card>
      <ExportCsv name="stock-levels" />
      {levels.isLoading && <Loading />}
      {levels.error ? <ErrorBox error={levels.error} /> : null}
      {levels.data && (levels.data.length === 0 ? <Empty>No stock yet. Receive some to see it here.</Empty> : (
        <div className="table-wrap">
          <table>
            <thead><tr><th>SKU</th><th>Name</th><th>Warehouse</th><th className="num">On hand</th><th className="num">Reserved</th><th className="num">Available</th><th className="num">Avg cost</th><th className="num">Value</th><th /></tr></thead>
            <tbody>
              {levels.data.map((l) => (
                <tr key={`${l.product_id}-${l.warehouse_id}`}>
                  <td><strong>{l.sku}</strong></td><td>{l.name}</td><td>{l.warehouse_code}</td>
                  <td className="num">{formatQty(l.on_hand)}</td><td className="num">{formatQty(l.reserved)}</td><td className="num">{formatQty(l.available)}</td>
                  <td className="num"><Money value={l.avg_cost} /></td><td className="num"><Money value={l.stock_value} /></td>
                  <td>{l.below_reorder && <span className="badge badge-red">Low stock</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </Card>
  );
}

function MovementsTab() {
  const moves = useMovements();
  return (
    <Card>
      <ExportCsv name="movements" />
      {moves.isLoading && <Loading />}
      {moves.error ? <ErrorBox error={moves.error} /> : null}
      {moves.data && (moves.data.length === 0 ? <Empty>No movements yet.</Empty> : (
        <div className="table-wrap">
          <table>
            <thead><tr><th>When</th><th>SKU</th><th>Warehouse</th><th>Type</th><th className="num">Quantity</th><th className="num">Unit cost</th><th>Source</th></tr></thead>
            <tbody>
              {moves.data.map((m) => (
                <tr key={m.id}>
                  <td>{formatDate(m.occurred_at)}</td><td><strong>{m.sku}</strong></td><td>{m.warehouse_code}</td><td><StatusBadge status={m.movement_type} /></td>
                  <td className="num">{formatQty(m.quantity)}</td><td className="num"><Money value={m.unit_cost} /></td><td>{m.source_type}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </Card>
  );
}

function ProductModal({ onClose }: { onClose: () => void }) {
  const toast = useToast();
  const [f, setF] = useState({ sku: "", name: "", unit: "pcs", sale_price: "", standard_cost: "", reorder_level: "" });
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const create = useAction((body: object) => api.post<Product>("/products", body));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate(
      { sku: f.sku, name: f.name, unit: f.unit, sale_price: f.sale_price || "0", standard_cost: f.standard_cost || "0", reorder_level: f.reorder_level || "0" },
      { onSuccess: (p) => { toast.success(`Product ${p.sku} created`); onClose(); } },
    );
  };
  return (
    <Modal title="New product" onClose={onClose}>
      <form onSubmit={submit} className="form">
        <div className="form-row">
          <Field label="SKU" hint="Letters, numbers, . _ -"><input value={f.sku} onChange={set("sku")} required pattern="[A-Za-z0-9._\-]+" autoFocus /></Field>
          <Field label="Unit"><input value={f.unit} onChange={set("unit")} required /></Field>
        </div>
        <Field label="Name"><input value={f.name} onChange={set("name")} required /></Field>
        <div className="form-row">
          <Field label="Sale price"><input type="number" min="0" step="0.01" value={f.sale_price} onChange={set("sale_price")} placeholder="0.00" /></Field>
          <Field label="Standard cost"><input type="number" min="0" step="0.01" value={f.standard_cost} onChange={set("standard_cost")} placeholder="0.00" /></Field>
          <Field label="Reorder level"><input type="number" min="0" step="1" value={f.reorder_level} onChange={set("reorder_level")} placeholder="0" /></Field>
        </div>
        <FormActions error={create.error} pending={create.isPending} submitLabel="Create product" onCancel={onClose} />
      </form>
    </Modal>
  );
}

function StockModal({ mode, product, onClose }: { mode: "receive" | "adjust"; product?: Product; onClose: () => void }) {
  const toast = useToast();
  const key = useIdempotencyKey();
  const products = useProducts();
  const warehouses = useWarehouses();
  const [productId, setProductId] = useState(product?.id ?? "");
  const [warehouseId, setWarehouseId] = useState("");
  const [quantity, setQuantity] = useState("");
  const [cost, setCost] = useState(product?.standard_cost && Number(product.standard_cost) > 0 ? String(Number(product.standard_cost)) : "");
  const [note, setNote] = useState("");
  const receive = mode === "receive";

  const send = useAction((body: object) => api.post<StockResult>(receive ? "/stock/receive" : "/stock/adjust", body, key.current()));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const body = receive
      ? { product_id: productId, warehouse_id: warehouseId, quantity, unit_cost: cost, reference: note || undefined }
      : { product_id: productId, warehouse_id: warehouseId, quantity_delta: quantity, reason: note, unit_cost: cost || undefined };
    send.mutate(body, {
      onSuccess: (r) => { key.renew(); toast.success(`Done. ${formatQty(r.stock.on_hand)} now on hand.`); onClose(); },
    });
  };

  return (
    <Modal title={receive ? "Receive stock" : "Adjust stock"} onClose={onClose}>
      <form onSubmit={submit} className="form">
        {!receive && <p className="muted small">Use a positive number to add stock, a negative one to remove it (for example after a count).</p>}
        {receive && <p className="muted small">Receiving here records stock without a purchase order. For supplier deliveries, receive against a purchase order instead so the ledger is updated too.</p>}
        <Field label="Product">
          <select value={productId} onChange={(e) => setProductId(e.target.value)} required>
            <option value="">Choose a product</option>
            {products.data?.map((p) => <option key={p.id} value={p.id}>{p.sku} - {p.name}</option>)}
          </select>
        </Field>
        <Field label="Warehouse">
          <select value={warehouseId} onChange={(e) => setWarehouseId(e.target.value)} required>
            <option value="">Choose a warehouse</option>
            {warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.code} - {w.name}</option>)}
          </select>
          {warehouses.data?.length === 0 && <small className="error">No warehouses yet. Close this and use "New warehouse" first.</small>}
        </Field>
        <div className="form-row">
          <Field label={receive ? "Quantity" : "Quantity change"}>
            <input type="number" step="any" min={receive ? "0.0001" : undefined} value={quantity} onChange={(e) => setQuantity(e.target.value)} required />
          </Field>
          <Field label={receive ? "Unit cost" : "Unit cost (only when adding)"}>
            <input type="number" min="0" step="0.01" value={cost} onChange={(e) => setCost(e.target.value)} required={receive} />
          </Field>
        </div>
        <Field label={receive ? "Reference (optional)" : "Reason"}>
          <input value={note} onChange={(e) => setNote(e.target.value)} required={!receive} minLength={receive ? undefined : 3} placeholder={receive ? "e.g. delivery note number" : "e.g. cycle count correction"} />
        </Field>
        <FormActions error={send.error} pending={send.isPending} submitLabel={receive ? "Receive stock" : "Apply adjustment"} onCancel={onClose} />
      </form>
    </Modal>
  );
}
