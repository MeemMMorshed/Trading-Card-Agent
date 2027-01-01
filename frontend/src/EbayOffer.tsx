import { useState } from "react";

type Props = {
  prepare: () => Promise<{url: string; amount: number}>;
  record: () => Promise<void>;
};

export function EbayOffer({prepare, record}: Props) {
  const [draft, setDraft] = useState<{url: string; amount: number}>();
  const [error, setError] = useState("");
  async function check() {
    setDraft(undefined);
    setError("");
    try {
      setDraft(await prepare());
    } catch (e) {
      setError(String(e));
    }
  }
  return <div className="panel">
    <p>On eBay, an accepted Best Offer commits you to buying and may charge your payment method immediately.</p>
    <button onClick={check}>Check offer limits</button>
    {error && <p role="alert">{error}</p>}
    {draft && <div className="toolbar">
      <a className="link" href={draft.url} target="_blank" rel="noreferrer">Review on eBay Canada</a>
      <button className="secondary" onClick={record}>Record offer I submitted on eBay for CAD {draft.amount.toFixed(2)}</button>
    </div>}
  </div>;
}
