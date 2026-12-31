import { useState, type FormEvent } from "react";

type Plan = {day: string; local_time: string; location: string};
type Props = {
  agreedPrice: string;
  profit: string;
  roi?: number;
  url?: string;
  pickup?: Plan;
  save: (plan: Plan) => Promise<void>;
};

export function DealHandoff({agreedPrice, profit, roi, url, pickup, save}: Props) {
  const [status, setStatus] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    try {
      await save({
        day: String(fields.get("day")),
        local_time: String(fields.get("local_time")),
        location: String(fields.get("location")).trim(),
      });
      setStatus("Private pickup plan saved.");
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Could not save the plan.");
    }
  }

  return <section className="panel">
    <h2>Price agreed · {agreedPrice}</h2>
    <p>Estimated profit {profit} {roi != null && <>· ROI {roi}%</>}</p>
    <p>You choose the pickup details and coordinate with the seller. This plan stays in your dashboard.</p>
    {url && <a className="link" href={url} target="_blank" rel="noreferrer">Open original listing</a>}
    <form onSubmit={submit}>
      <div className="formgrid">
        <label>Pickup date<input type="date" required name="day" defaultValue={pickup?.day} /></label>
        <label>Local time<input type="time" required name="local_time" defaultValue={pickup?.local_time} /></label>
        <label>Meeting place<input required name="location" maxLength={240} defaultValue={pickup?.location} /></label>
      </div>
      <button>Save pickup plan</button>
      {status && <p role="status">{status}</p>}
    </form>
  </section>;
}
