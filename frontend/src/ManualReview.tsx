import { useState, type FormEvent } from "react";

type Props = {
  revision: number;
  save: (review: object) => Promise<void>;
};

export function ManualReview({revision, save}: Props) {
  const [count, setCount] = useState(3);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const read = (name: string) => String(fields.get(name) ?? "").trim();
    const sales = Array.from({length: count}, (_, i) => ({
      source: read("source" + i), url: read("url" + i),
      sold_on: read("date" + i), amount_cad: Number(read("amount" + i)),
    }));
    setBusy(true);
    setError("");
    try {
      await save({
        revision, sales, confirmed: true,
        name: read("name"), catalog_id: read("catalog_id"), set_name: read("set_name"),
        collector_number: read("collector_number"), language: read("language"),
        edition: read("edition"), variant: read("variant"), holo: read("holo"),
        condition: read("condition"), grading_company: read("grading_company"),
        grade: read("grade") ? Number(read("grade")) : null,
      });
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not save evidence");
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="panel">
      <summary>Verify a single card and enter sales</summary>
      <form onSubmit={submit}>
        <p>Check the card against its catalog entry. Use distinct completed sales from the past 90 days.</p>
        <div className="formgrid">
          {Object.entries({
            name: "Card name", catalog_id: "Catalog ID", set_name: "Set name",
            collector_number: "Collector number", language: "Language",
            edition: "Edition", variant: "Variant", condition: "Condition",
          }).map(([field, label]) => <label key={field}>{label}<input name={field} required /></label>)}
          <label>Finish<select name="holo" required defaultValue="">
            <option value="" disabled>Choose finish</option>
            <option>holo</option><option>reverse holo</option><option>non-holo</option>
          </select></label>
          <label>Grading company (optional)<input name="grading_company" /></label>
          <label>Grade (optional)<input name="grade" type="number" min=".01" max="10" step="any" /></label>
        </div>
        {Array.from({length: count}, (_, i) => <fieldset key={i}>
          <legend>Completed sale {i+1}</legend>
          <div className="formgrid">
            <label>Source<input required name={"source"+i} /></label>
            <label>Sale URL<input required name={"url"+i} type="url" /></label>
            <label>Sale date<input required name={"date"+i} type="date" /></label>
            <label>Amount (CAD)<input required name={"amount"+i} type="number" min=".01" step=".01" /></label>
          </div>
        </fieldset>)}
        <div className="toolbar">
          {count < 30 && <button type="button" className="secondary" onClick={()=>setCount(count+1)}>Add sale</button>}
          {count > 3 && <button type="button" className="secondary" onClick={()=>setCount(count-1)}>Remove last sale</button>}
        </div>
        <label><input type="checkbox" required />I verified this listing contains one card and each sale matches its identity, condition and grade.</label>
        <button disabled={busy}>Calculate value</button>
        {error && <p role="alert">{error}</p>}
      </form>
    </details>
  );
}
