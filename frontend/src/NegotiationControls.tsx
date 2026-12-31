import { useState, type FormEvent } from "react";

type Action = (path: string, body?: unknown) => Promise<void>;

export function SellerReply({id, offer, replyTo, act}: {id: number; offer?: number; replyTo?: string; act: Action}) {
  const [kind, setKind] = useState("counter");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    try {
      await act("conversations/" + id + "/seller", {
        event_id: crypto.randomUUID(), reply_to: replyTo,
        message: String(fields.get("message")).trim(),
        asking: kind === "counter" ? Number(fields.get("price")) : kind === "acceptance" ? offer : null,
        accepted: kind === "acceptance",
        declined: kind === "decline",
      });
    } finally {
      setBusy(false);
    }
  }

  return <form className="panel" onSubmit={submit}>
    <div className="formgrid">
      <label>Seller response<select value={kind} onChange={e=>setKind(e.target.value)}>
        <option value="counter">Counteroffer</option>
        {offer != null && <option value="acceptance">Accepted CAD {offer.toFixed(2)}</option>}
        <option value="decline">Declined</option>
        <option value="reply">Other reply</option>
      </select></label>
      {kind === "counter" && <label>Seller price (CAD)
        <input name="price" type="number" min=".01" step=".01" required />
      </label>}
      <label>Seller message<input name="message" required maxLength={5000} pattern=".*\S.*" /></label>
    </div>
    <button disabled={busy}>Record response</button>
  </form>;
}

export function OfferEditor({id, pending, act}: {
  id: number; pending?: {id: string; offer: number}; act: Action
}) {
  return <form className="toolbar" onSubmit={event=>{
    event.preventDefault();
    const price = Number(new FormData(event.currentTarget).get("price"));
    void act("conversations/" + id + "/edit-offer", {pending_id: pending?.id ?? "", price});
  }}>
    <label>Offer (CAD)<input type="number" name="price" min=".01" step=".01" required
      defaultValue={pending?.offer} /></label>
    <button className="secondary">{pending ? "Update draft" : "Draft offer"}</button>
  </form>;
}

export function SellerHandoff({prepare, confirm}: {
  prepare: () => Promise<{message: string; url: string | null}>;
  confirm: () => Promise<void>;
}) {
  const [link, setLink] = useState<string | null>();
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  async function copyOffer() {
    setBusy(true);
    setLink(undefined);
    try {
      const draft = await prepare();
      setLink(draft.url);
      try {
        await navigator.clipboard.writeText(draft.message);
        setStatus("Copied. Open the listing and paste the offer in Messenger.");
      } catch {
        setStatus("Copy the proposal above manually, then open the listing.");
      }
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Could not check this offer.");
    } finally {
      setBusy(false);
    }
  }

  return <div className="panel">
    <button type="button" disabled={busy} onClick={copyOffer}>Check and copy offer</button>
    {status && <p role="status">{status}</p>}
    {link !== undefined && <div className="toolbar">
      {link && <a className="link" href={link} target="_blank" rel="noreferrer">Open Marketplace listing</a>}
      <button type="button" className="secondary" onClick={confirm}>Confirm manually sent</button>
    </div>}
  </div>;
}
