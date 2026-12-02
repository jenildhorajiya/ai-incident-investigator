import { AgentFollowUp, ArtifactLinks, OutcomeFigures, RunDetails } from "./figures";
import { latest, methodology, percent, runs, strategies, strategyKeys } from "./runs";

export const metadata = { title: "Benchmarks" };
export default function Benchmarks() {
  return (
    <>
      <header className="page-heading">
        <h1>Benchmarks</h1>
        <p>Checkout incident evaluation · <a href={methodology}>Method and reproduction</a></p>
      </header>
      <div className="stack">
        <AgentFollowUp />
        {runs.map((run) => {
          const { data, title, source, note } = run;
          return (
            <section className="panel" key={source}>
              <h2>{title}</h2>
              <RunDetails run={run} />
              <p className="muted">{data.config.model_requested
                ? `${data.config.model_requested} · ${data.config.limits.output_tokens} output-token limit per call`
                : "Rules only"}</p>
              <p className="muted">{note}</p>
              {run === latest ? <>
                <p>Rules and Single Pass used a fixed telemetry bundle. LangGraph selected tools within the incident window. Figures use attempted trials as the denominator.</p>
                <OutcomeFigures />
              </> : null}
              <div className="table-scroll">
                <table aria-label={title}>
                  <thead>
                    <tr><th scope="col">Strategy</th><th scope="col">Attempts</th>
                      <th scope="col">Completed</th><th scope="col">Root-cause accuracy</th><th scope="col">Citation validity</th>
                      <th scope="col">Mean time</th><th scope="col">Estimated cost</th></tr>
                  </thead>
                  <tbody>
                    {strategyKeys.map((key) => {
                      const score = data.aggregates[key];
                      if (score.attempted_runs === 0) return null;
                      return <tr key={key}>
                        <th scope="row">{strategies[key]}</th><td>{score.attempted_runs}</td>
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
              <ArtifactLinks run={run} />
            </section>
          );
        })}
      </div>
    </>
  );
}
