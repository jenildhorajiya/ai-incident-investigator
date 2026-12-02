import { ComparisonSources, OutcomeFigures } from "./figures";
import { agentMethodology, comparisonRows, comparisons, latest, methodology, percent, strategies } from "./runs";

export const metadata = { title: "Benchmarks" };

export default function Benchmarks() {
  return (
    <>
      <header className="page-heading">
        <h1>Benchmarks</h1>
        <p>Checkout incident evaluation · <a href={methodology}>Method and reproduction</a> · <a href={agentMethodology}>LangGraph rerun protocol</a></p>
      </header>
      <div className="stack">
        {comparisons.map((comparison) => (
          <section className="panel" key={comparison.id} aria-labelledby={comparison.id}>
            <h2 id={comparison.id}>{comparison.title}</h2>
            <p>{comparison.note}</p>
            {comparison === latest ? <OutcomeFigures /> : null}
            <div className="table-scroll">
              <table aria-label={comparison.title}>
                <thead>
                  <tr>
                    <th scope="col">Strategy</th><th scope="col">Capture seed</th><th scope="col">Output limit per call</th>
                    <th scope="col">Attempts</th><th scope="col">Completed</th><th scope="col">Root-cause accuracy</th>
                    <th scope="col">Evidence-supported</th><th scope="col">Citation validity</th>
                    <th scope="col">Mean time</th><th scope="col">Estimated cost</th>
                  </tr>
                </thead>
                <tbody>
                  {comparisonRows(comparison).map(([key, { data }]) => {
                    const score = data.aggregates[key];
                    return (
                      <tr key={key}>
                        <th scope="row">{strategies[key]}</th><td>{data.heldout_seed}</td>
                        <td>{key === "rules" ? "—" : data.config.limits.output_tokens.toLocaleString("en-US")}</td>
                        <td>{score.attempted_runs}</td><td>{percent(score.completion_rate)}</td>
                        <td>{percent(score.root_cause_accuracy)}</td>
                        <td>{score.evidence_support === null ? "—" : `${Math.round(score.evidence_support * score.evidence_support_denominator)}/${score.attempted_runs}`}</td>
                        <td>{percent(score.citation_validity)}</td>
                        <td>{score.mean_latency_ms === null ? "—" : `${score.mean_latency_ms.toLocaleString("en-US", { maximumFractionDigits: 2 })} ms`}</td>
                        <td>{score.estimated_cost_nanos === null ? "—" : `$${(score.estimated_cost_nanos / 1e9).toFixed(7).replace(/\.?0+$/, "")}`}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="metadata">Evidence-supported counts conclusions that passed the signature check out of all attempts. Citation validity covers evaluated citations, including those in incomplete outputs. Estimated cost totals all attempts. A dash indicates no applicable measurement.</p>
            <ComparisonSources comparison={comparison} />
          </section>
        ))}
      </div>
    </>
  );
}
