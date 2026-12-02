import rules from "../../../../evals/incidents/heldout-73-v1/results.json";
import original from "../../../../evals/incidents/heldout-73-paid-v1/results.json";
import paid from "../../../../evals/incidents/heldout-73-paid-v2/results.json";

export const metadata = { title: "Benchmarks" };
const strategies = { rules: "Rules baseline", "single-pass": "Single pass", agent: "LangGraph agent" } as const;
const percent = (value: number | null) =>
  value === null ? "—" : `${(value * 100).toFixed(value * 100 % 1 ? 1 : 0)}%`;

export default function Benchmarks() {
  return (
    <>
      <header className="page-heading">
        <h1>Benchmarks</h1>
        <p>{paid.scenario_count} held-out fault scenarios · Seed {paid.heldout_seed}</p>
      </header>
      <div className="stack">
        {[
          {
            data: paid, title: "Model comparison", source: "heldout-73-paid-v2",
            revision: "bc400ddadcd08b6233a22dfec91f69ddb3047f1c",
            note: "The updated run used the same six captures, higher output allowance, and revised evidence instructions.",
          },
          {
            data: original, title: "Original model comparison", source: "heldout-73-paid-v1",
            revision: "5787b2a6d0509ea1da7a93c7943b132d2ed3c0d9",
            note: "Three Single Pass responses used the full 900-token allowance. The original run did not record why three LangGraph responses stopped. Of the six other drafts, four had no conclusion and two cited only one telemetry signal for their conclusion.",
          },
          {
            data: rules, title: "Repeated rules baseline", source: "heldout-73-v1",
            revision: "5787b2a6d0509ea1da7a93c7943b132d2ed3c0d9",
            note: "This run measured the rules baseline twice on each scenario.",
          },
        ].map(({ data, title, source, revision, note }) => (
          <section className="panel" key={source}>
            <h2>{title}</h2>
            <p className="muted">{data.config.model_requested
              ? `${data.config.model_requested} · ${data.config.limits.output_tokens} output-token limit per call · ${data.repetitions} repetition`
              : `${data.repetitions} repetitions · Rules only`}</p>
            <p className="muted">{note}</p>
            <div className="table-scroll">
              <table aria-label={title}>
                <thead>
                  <tr><th scope="col">Strategy</th><th scope="col">Attempts</th>
                    <th scope="col">Completed</th><th scope="col">Root-cause accuracy</th><th scope="col">Citation validity</th>
                    <th scope="col">Mean time</th><th scope="col">Estimated cost</th></tr>
                </thead>
                <tbody>
                  {Object.entries(strategies).map(([key, label]) => {
                    const score = data.aggregates[key as keyof typeof strategies];
                    if (score.attempted_runs === 0) return null;
                    return <tr key={key}>
                      <th scope="row">{label}</th><td>{score.attempted_runs}</td>
                      <td>{percent(score.completion_rate)}</td><td>{percent(score.root_cause_accuracy)}</td>
                      <td>{percent(score.citation_validity)}</td>
                      <td>{score.mean_latency_ms === null ? "—" : `${score.mean_latency_ms.toLocaleString("en-US", { maximumFractionDigits: 2 })} ms`}</td>
                      <td>{score.estimated_cost_nanos === null ? "—" : `$${(score.estimated_cost_nanos / 1e9).toFixed(7).replace(/\.?0+$/, "")}`}</td>
                    </tr>;
                  })}
                </tbody>
              </table>
            </div>
            <p className="metadata">A dash indicates no measured value. Citation validity counts evaluated citations, including those in incomplete outputs. Estimated cost is the total for all attempts.</p>
            <div className="artifact-links">
              {["json", "csv"].map((format) => <a key={format}
                href={`https://github.com/jenildhorajiya/ai-incident-investigator/blob/${revision}/evals/incidents/${source}/results.${format}`}>View {format.toUpperCase()} artifact</a>)}
            </div>
          </section>
        ))}
      </div>
    </>
  );
}
