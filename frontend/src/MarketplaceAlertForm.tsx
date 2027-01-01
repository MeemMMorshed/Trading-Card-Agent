import { useState, type FormEvent } from "react";

type Alert = {
  url: string;
  title: string;
  asking: number;
  location_label: string;
  description: string;
  images: string[];
};

export function MarketplaceAlertForm({ importAlert, ebay = false }: {
  importAlert: (alert: Alert) => Promise<unknown>;
  ebay?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const value = (name: string) => String(fields.get(name) ?? "").trim();
    setBusy(true);
    setStatus("");
    try {
      await importAlert({
        url: value("url"),
        title: value("title"),
        asking: Number(value("asking")),
        location_label: value("location"),
        description: value("description"),
        images: value("images").split("\n").map(url => url.trim()).filter(Boolean),
      });
      form.reset();
      setStatus("Listing saved. Open it in Listings to verify its location.");
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Could not import this alert.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="panel" onSubmit={submit}>
      <h2>{ebay ? "Import an eBay Canada listing" : "Import a Marketplace alert"}</h2>
      <p>{ebay ? "Choose a Canadian listing with local pickup and Best Offer. Enter the price in CAD." : "Copy the details from a Facebook notification or listing."}</p>
      <div className="formgrid">
        <label>{ebay ? "eBay item URL" : "Marketplace item URL"}<input name="url" type="url" required /></label>
        <label>Listing title<input name="title" maxLength={250} required /></label>
        <label>Asking price (CAD)<input name="asking" type="number" min="0" step="0.01" required /></label>
        <label>Reported city or neighborhood<input name="location" maxLength={250} /></label>
      </div>
      <label>Description (optional)<textarea name="description" maxLength={10000} rows={3} /></label>
      <label>Image URLs (optional, one per line)<textarea name="images" rows={2} /></label>
      <button type="submit" disabled={busy}>{busy ? "Importing…" : "Import listing"}</button>
      {status && <p role="status">{status}</p>}
    </form>
  );
}
