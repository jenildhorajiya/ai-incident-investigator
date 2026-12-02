import { agentMethodology, comparisonRows, latest, methodology, percent, repository, strategies, type BenchmarkRun, type Comparison } from "./runs";

function RunDetails({ run }: { run: BenchmarkRun }) {
  const { data, source } = run;
  return (
    <div className="benchmark-details">
      <p>Checkout replay v1 · seed {data.heldout_seed} · {data.scenario_count} scenarios · {data.repetitions} {data.repetitions === 1 ? "repetition" : "repetitions"}{data.config.model_requested ? ` · ${data.config.model_requested}` : ""}</p>
      <p className="metadata">Results bundle <code>{source}</code> · Artifact schema v{data.schema_version}<br />Benchmark run <code>{data.benchmark_id}</code></p>
    </div>
  );
}

export function ComparisonSources({ comparison }: { comparison: Comparison }) {
  const runs = new Set(Object.values(comparison.rows));
  return (
    <div className="stack">
      {[...runs].map((run) => (
        <div key={run.source}>
          <p><strong>{run.title}</strong></p>
          <RunDetails run={run} />
          <ArtifactLinks run={run} />
        </div>
      ))}
    </div>
  );
}

function ArtifactLinks({ run }: { run: BenchmarkRun }) {
  return (
    <div className="artifact-links">
      {["json", "csv"].map((format) => (
        <a key={format} href={`${repository}/blob/${run.revision}/evals/incidents/${run.source}/results.${format}`}>
          View {format.toUpperCase()} artifact
        </a>
      ))}
    </div>
  );
}

const outcomes = [
  { field: "completion_rate", name: "Report completion" },
  { field: "root_cause_accuracy", name: "Correct root cause" },
] as const;

export function OutcomeFigures() {
  return (
    <div className="benchmark-figures">
      {outcomes.map(({ field, name }) => (
        <figure className="benchmark-figure" key={field} aria-label={name}>
          <figcaption>{name}</figcaption>
          <ul>
            {comparisonRows(latest).map(([strategy, run]) => {
              const score = run.data.aggregates[strategy];
              const value = score[field];
              if (value === null) return null;
              const count = Math.round(value * score.attempted_runs);
              return (
                <li key={strategy}>
                  <div className="benchmark-figure-row">
                    <span>{strategies[strategy]} · seed {run.data.heldout_seed}</span>
                    <span>{count}/{score.attempted_runs} · {percent(value)}</span>
                  </div>
                  <div className="bar-track" aria-hidden="true">
                    <div className="bar incident" style={{ width: `${value * 100}%` }} />
                  </div>
                </li>
              );
            })}
          </ul>
        </figure>
      ))}
    </div>
  );
}

export function CaseStudyFigures() {
  return (
    <section className="panel" aria-labelledby={latest.id}>
      <h3 id={latest.id}>{latest.title}</h3>
      <p>{latest.note}</p>
      <OutcomeFigures />
      <ComparisonSources comparison={latest} />
      <p><a href={methodology}>Evaluation and reproduction instructions</a></p>
      <p><a href={`${agentMethodology}#temporary-output-limit-check`}>Higher-limit run and reproduction</a></p>
    </section>
  );
}
