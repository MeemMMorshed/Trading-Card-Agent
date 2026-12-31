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
