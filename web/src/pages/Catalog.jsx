
import { useMemo, useState } from "react";
import { del, get, patch, post, upload } from "../api";
import Icon from "../icons";
import { Field, formToObject, Loading, Modal, money, qty, useLoad, useModal, useToast, words } from "../ui";

const RULES = [
  ["fixed", "Fixed number"],
  ["per_bed", "Per bed"],
  ["per_guest", "Per guest"],
  ["per_bedroom", "Per bedroom"],
  ["per_bedroom_plus_one", "Per bedroom + 1"],
  ["per_bathroom", "Per bathroom"],
];

const ruleText = (i) =>
  i.qty_rule === "fixed"
    ? `${qty(i.qty)}`
    : i.qty_rule === "per_bedroom_plus_one"
      ? `${qty(i.qty)} per bedroom + 1`
      : `${qty(i.qty)} ${words(i.qty_rule)}`;

const duplicateLabel = (status) => ({
  new: "New product — will create",
  already_exists: "Existing product — will update",
  possible_duplicate: "Possible duplicate — review before selecting",
  duplicate_in_upload: "Repeated in attachment",
}[status] || "Needs review");

const initialSelection = (product) =>
  product.duplicate_status === "already_exists" ||
  (product.confidence >= 0.7 && (!product.duplicate_status || product.duplicate_status === "new"));

export default function Catalog() {
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(() => get("/catalog"), []);

  const [q, setQ] = useState("");
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [attachments, setAttachments] = useState([]);
  const [products, setProducts] = useState([]);
  const [attachmentNames, setAttachmentNames] = useState([]);

  const groups = useMemo(() => {
    const t = q.trim().toLowerCase();
    const g = {};

    for (const i of data || []) {
      if (
        !t ||
        `${i.name} ${i.category} ${i.description || ""} ${i.search_name || ""}`
          .toLowerCase()
          .includes(t)
      ) {
        (g[i.category] ||= []).push(i);
      }
    }

    return Object.entries(g).sort(([a], [b]) => a.localeCompare(b));
  }, [data, q]);

  const selectedCount = products.filter((p) => p.selected).length;

  const updateProduct = (index, field, value) => {
    setProducts((current) =>
      current.map((product, i) =>
        i === index ? { ...product, [field]: value } : product
      )
    );
  };

  const extractAttachments = async (fileList) => {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    if (files.length > 10) {
      toast("Upload no more than 10 files at once.", "error");
      return;
    }
    const allowed = /\.(csv|xlsx|docx|pdf|jpg|jpeg|png)$/i;
    const invalid = files.find((file) => !allowed.test(file.name));
    if (invalid) {
      toast(`Unsupported file: ${invalid.name}. Upload CSV, XLSX, DOCX, PDF, JPG or PNG.`, "error");
      return;
    }
    const tooLarge = files.find((file) => file.size > 15 * 1024 * 1024);
    if (tooLarge) {
      toast(`${tooLarge.name} exceeds the 15 MB per-file limit.`, "error");
      return;
    }
    if (files.reduce((sum, file) => sum + file.size, 0) > 50 * 1024 * 1024) {
      toast("Combined upload size cannot exceed 50 MB.", "error");
      return;
    }

    setUploading(true);
    setAttachments([]);
    setAttachmentNames([]);
    setProducts([]);
    try {
      const body = new FormData();
      files.forEach((file) => body.append("files", file));
      const result = await upload("/catalog/attachments/extract", body);
      setAttachments(result.attachment_keys || [result.attachment_key]);
      setAttachmentNames(result.filenames || files.map((file) => file.name));
      setProducts((result.products || []).map((product) => ({
        ...product,
        selected: initialSelection(product),
      })));
      toast(`Extracted ${result.total_products || 0} product(s) from ${result.total_files || files.length} file(s). Review before saving.`);
    } catch (err) {
      toast(err.message || "Attachment extraction failed.", "error");
    } finally {
      setUploading(false);
    }
  };

  const confirmProducts = async () => {
    if (!attachments.length) {
      toast("Upload an attachment first.", "error");
      return;
    }

    const selected = products.filter((p) => p.selected);

    if (!selected.length) {
      toast("Select at least one product to save.", "error");
      return;
    }

    const invalid = selected.find(
      (p) =>
        !String(p.name || "").trim() ||
        !Number.isFinite(Number(p.unit_price ?? 0)) ||
        Number(p.unit_price ?? 0) < 0 ||
        !Number.isFinite(Number(p.quantity ?? 1)) ||
        Number(p.quantity ?? 1) <= 0
    );

    if (invalid) {
      toast(
        `Check the name, quantity and price for "${invalid.name || "unnamed product"}".`,
        "error"
      );
      return;
    }

    setSaving(true);

    try {
      const result = await post("/catalog/attachments/confirm", {
        attachment_keys: attachments,
        products: selected.map((p) => ({
          ...p,
          selected: true,
        })),
      });

      toast(
        `Created ${result.created_count ?? result.saved_count} new, updated ${result.updated_count ?? 0}, skipped ${result.skipped_count} product(s).`
      );

      setAttachments([]);
      setAttachmentNames([]);
      setProducts([]);
      reload();
    } catch (err) {
      toast(err.message || "Could not save catalog products.", "error");
    } finally {
      setSaving(false);
    }
  };

  const clearReview = () => {
    setAttachments([]);
    setAttachmentNames([]);
    setProducts([]);
  };

  const remove = (i) =>
    open((close) => (
      <Modal
        title={`Delete ${i.name}?`}
        danger
        ok="Delete"
        onClose={close}
        text="It's removed from every property's checklist. Past inspections and orders that used it keep their history."
        onSubmit={async () => {
          await del(`/catalog/${i.id}`);
          toast(`${i.name} deleted`);
          reload();
        }}
      />
    ));

  const importList = () =>
    open((close) => (
      <Modal
        title="Import the master item list"
        ok="Import"
        onClose={close}
        text="Upload a CSV with these columns: name, category, price, rule, qty, store, link, item_type, decor. Items with the same name are updated."
        onSubmit={async (fd) => {
          const file = fd.get("file");

          if (!file || !file.size) {
            throw new Error("Choose a CSV file first");
          }

          const body = new FormData();
          body.append("file", file);

          const res = await upload(
            `/catalog/import?replace=${fd.has("replace")}`,
            body
          );

          toast(
            `Imported: ${res.created} new, ${res.updated} updated${
              res.errors?.length
                ? `, ${res.errors.length} row(s) skipped. ${res.errors[0]}`
                : ""
            }`,
            res.errors?.length ? "error" : ""
          );

          reload();
        }}
      >
        <label className="field wide">
          CSV file
          <input type="file" name="file" accept=".csv,text/csv" required />
        </label>

        <label className="check">
          <input type="checkbox" name="replace" />
          Replace the whole list (items that aren't in the file are hidden)
        </label>
      </Modal>
    ));

  const form = (i = {}) =>
    open((close) => (
      <Modal
        title={i.id ? `Edit ${i.name}` : "Add a catalog item"}
        ok="Save"
        wide
        onClose={close}
        onSubmit={async (fd) => {
          const o = formToObject(fd, {
            numbers: ["qty", "unit_price_estimate"],
          });

          o.condition_field = null;
          o.condition_value = null;

          if (i.id) {
            await patch(`/catalog/${i.id}`, o);
          } else {
            await post("/catalog", o);
          }

          toast("Catalog saved");
          reload();
        }}
      >
        <div className="grid">
          {!i.id && (
            <Field name="key" label="Key" required placeholder="door_mat" />
          )}

          <Field name="name" label="Name" value={i.name} required />
          <Field name="category" label="Category" value={i.category} required />
          <Field name="unit" label="Unit" value={i.unit || "pcs"} />

          <Field
            name="qty_rule"
            label="How many"
            value={i.qty_rule || "fixed"}
            options={RULES}
          />

          <Field
            name="qty"
            label="Quantity"
            type="number"
            step="0.5"
            min={0}
            value={i.qty ?? 1}
          />

          <Field
            name="unit_price_estimate"
            label="Price each"
            type="number"
            min={0.01}
            step="0.01"
            value={i.unit_price_estimate || ""}
            required
          />

          <Field
            name="search_name"
            label="Search online as (optional)"
            value={i.search_name}
            wide
            placeholder="e.g. Prestige PKOSS 1.5L electric kettle"
            hint="Brand or exact product the agent looks for in online shops."
          />

          <Field
            name="store_sku"
            label="Online store SKU"
            value={i.store_sku}
          />

          <Field
            name="description"
            label="Description"
            type="textarea"
            value={i.description}
            wide
          />
        </div>
      </Modal>
    ));

  return (
    <>
      <div className="page-head">
        <div>
          <p className="eyebrow">Setup</p>
          <h1>Catalog</h1>
          <p className="muted">
            What every guest-ready property needs. Quantities scale with each
            property's size.
          </p>
        </div>

        <div className="actions">
          <button className="btn ghost" onClick={importList}>
            Import list
          </button>

          <button className="btn primary" onClick={() => form()}>
            <Icon name="plus" size={16} />
            Add item
          </button>
        </div>
      </div>

      <section className="card" style={{ padding: 20, marginBottom: 20 }}>
        <h2>Upload supplier catalog</h2>

        <p className="muted">
          Upload one or multiple supplier lists, setup checklists, or product
          documents (including scanned PDFs). The agent reads them together,
          merges duplicate items across files, and prepares one clean list for
          review. Missing prices can be added later. Nothing is saved until you
          confirm.
        </p>

        <label className="field wide">
          Supplier attachment
          <input
            type="file"
            accept=".csv,.xlsx,.docx,.pdf,.jpg,.jpeg,.png"
            disabled={uploading || saving}
            multiple
            onChange={(e) => {
              extractAttachments(e.target.files);
              e.target.value = "";
            }}
          />
        </label>

        {uploading && (
          <p className="muted">Extracting product details. Please wait…</p>
        )}

        {attachments.length > 0 && (
          <p className="muted">
            Original attachments stored: <strong>{attachmentNames.join(", ")}</strong>
          </p>
        )}
      </section>

      {attachments.length > 0 && (
        <section className="card" style={{ padding: 20, marginBottom: 20 }}>
          <div className="card-head">
            <div>
              <h2>Review extracted products</h2>
              <p className="muted">
                {products.length} extracted · {selectedCount} selected for saving
              </p>
            </div>

            <button
              type="button"
              className="btn ghost"
              onClick={clearReview}
              disabled={saving}
            >
              Clear review
            </button>
          </div>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Select</th>
                  <th>Product</th>
                  <th>Source file</th>
                  <th>Category</th>
                  <th>Quantity</th>
                  <th>Unit</th>
                  <th>Unit price</th>
                  <th>SKU</th>
                  <th>Confidence / Match</th>
                </tr>
              </thead>

              <tbody>
                {products.map((p, index) => (
                  <tr key={`${p.name}-${index}`}>
                    <td>
                      <input
                        type="checkbox"
                        checked={Boolean(p.selected)}
                        onChange={(e) =>
                          updateProduct(index, "selected", e.target.checked)
                        }
                        aria-label={`Select ${p.name}`}
                      />
                    </td>

                    <td>
                      <input
                        value={p.name || ""}
                        onChange={(e) =>
                          updateProduct(index, "name", e.target.value)
                        }
                        aria-label="Product name"
                      />

                      <textarea
                        rows={2}
                        value={p.description || ""}
                        onChange={(e) =>
                          updateProduct(index, "description", e.target.value)
                        }
                        placeholder="Description"
                        aria-label="Product description"
                      />
                    </td>

                    <td><small className="muted">{p.source_filename || "—"}</small></td>

                    <td>
                      <input
                        value={p.category || ""}
                        onChange={(e) =>
                          updateProduct(index, "category", e.target.value)
                        }
                        aria-label="Category"
                      />
                    </td>

                    <td>
                      <input
                        type="number"
                        min="0.01"
                        step="0.01"
                        value={p.quantity ?? 1}
                        onChange={(e) =>
                          updateProduct(index, "quantity", e.target.value)
                        }
                        aria-label="Quantity"
                      />
                    </td>

                    <td>
                      <input
                        value={p.unit || "pcs"}
                        onChange={(e) =>
                          updateProduct(index, "unit", e.target.value)
                        }
                        aria-label="Unit"
                      />
                    </td>

                    <td>
                      <input
                        type="number"
                        min="0"
                        step="0.01"
                        placeholder="Not provided"
                        value={p.unit_price ?? ""}
                        onChange={(e) =>
                          updateProduct(index, "unit_price", e.target.value)
                        }
                        aria-label="Unit price"
                      />
                      {p.currency && (
                        <small className="muted">{p.currency}</small>
                      )}
                    </td>

                    <td>
                      <input
                        value={p.sku || ""}
                        onChange={(e) =>
                          updateProduct(index, "sku", e.target.value)
                        }
                        aria-label="SKU"
                      />
                    </td>

                    <td>
                      <strong>
                        {Math.round((p.confidence || 0) * 100)}%
                      </strong>

                      <div className="muted">
                        {duplicateLabel(p.duplicate_status)}
                      </div>

                      {p.matched_catalog_item && (
                        <small className="muted">
                          Matches: {p.matched_catalog_item.name}
                        </small>
                      )}

                      {p.matched_uploaded_product && (
                        <small className="muted">
                          Repeats row {p.matched_uploaded_product.index}
                        </small>
                      )}

                      {p.notes && (
                        <small className="muted">{p.notes}</small>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="actions" style={{ marginTop: 16 }}>
            <button
              type="button"
              className="btn primary"
              disabled={saving || selectedCount === 0}
              onClick={confirmProducts}
            >
              {saving ? "Saving…" : `Confirm and Save (${selectedCount})`}
            </button>
          </div>

          <p className="muted">
            New products are created. Exact matches already in the catalog are selected for update. Possible matches and repeated rows are left unchecked for review; repeated rows are not inserted twice.
          </p>
        </section>
      )}

      {!data ? (
        <Loading error={error} retry={reload} />
      ) : (
        <>
          <div className="filters">
            <label className="search">
              <Icon name="search" />
              <input
                type="search"
                placeholder={`Search ${data.length} items`}
                value={q}
                onChange={(e) => setQ(e.target.value)}
                aria-label="Search catalog"
              />
            </label>
          </div>

          {groups.length ? (
            groups.map(([cat, items]) => (
              <section key={cat} className="card cat-block">
                <header className="card-head">
                  <h2>
                    {cat} <small>{items.length} items</small>
                  </h2>
                </header>

                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Item</th>
                        <th>How many</th>
                        <th className="num">Price each</th>
                        <th>Searched online as</th>
                        <th />
                      </tr>
                    </thead>

                    <tbody>
                      {items.map((i) => (
                        <tr key={i.id}>
                          <td>
                            <strong>{i.name}</strong>
                            {i.description && (
                              <div className="muted">{i.description}</div>
                            )}
                          </td>

                          <td>
                            {ruleText(i)}{" "}
                            <span className="muted">{i.unit}</span>
                          </td>

                          <td className="num">
                            {money(i.unit_price_estimate)}
                          </td>

                          <td>
                            {i.search_name || (
                              <span className="muted">Item name</span>
                            )}
                          </td>

                          <td className="num">
                            <button
                              className="icon-btn"
                              onClick={() => form(i)}
                              aria-label={`Edit ${i.name}`}
                              title="Edit"
                            >
                              <Icon name="edit" size={16} />
                            </button>

                            <button
                              className="icon-btn"
                              onClick={() => remove(i)}
                              aria-label={`Delete ${i.name}`}
                              title="Delete"
                            >
                              <Icon name="trash" size={16} />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            ))
          ) : (
            <div className="empty-state">
              <Icon name="book" size={34} />
              <h2>{q ? "Nothing matches" : "The catalog is empty"}</h2>
            </div>
          )}
        </>
      )}

      {modal}
    </>
  );
}
