import { agentFollowUps, agentMethodology, latest, methodology, percent, repository, strategies, strategyKeys, type BenchmarkRun } from "./runs";

export function RunDetails({ run }: { run: BenchmarkRun }) {
  const { data, source } = run;
  return (
    <div className="benchmark-details">
      <p>Checkout replay v1 · seed {data.heldout_seed} · {data.scenario_count} scenarios · {data.repetitions} {data.repetitions === 1 ? "repetition" : "repetitions"}</p>
      <p className="metadata">Results bundle <code>{source}</code> · Artifact schema v{data.schema_version}<br />Benchmark run <code>{data.benchmark_id}</code></p>
    </div>
  );
}

export function ArtifactLinks({ run }: { run: BenchmarkRun }) {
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
            {strategyKeys.map((strategy) => {
              const score = latest.data.aggregates[strategy];
              const value = score[field];
              if (value === null) return null;
              const count = Math.round(value * score.attempted_runs);
              return (
                <li key={strategy}>
                  <div className="benchmark-figure-row">
                    <span>{strategies[strategy]}</span>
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
    <section className="panel" aria-label="Held-out comparison">
      <RunDetails run={latest} />
      <OutcomeFigures />
      <ArtifactLinks run={latest} />
      <a href={methodology}>Evaluation and reproduction instructions</a>
    </section>
  );
}

export function AgentFollowUp() {
  return (
    <section className="panel" aria-labelledby="agent-follow-up">
      <h2 id="agent-follow-up">Revised LangGraph agent</h2>
      <p>The agent compared baseline and incident traces across six fault templates. The two seed-107 runs used the same captures and backend code. The output-token allowance was the only configuration change.</p>
      {agentFollowUps.map((run) => {
        const score = run.data.aggregates.agent;
        const attempts = score.attempted_runs;
        const correct = Math.round(score.root_cause_accuracy * attempts);
        const supported = Math.round(score.evidence_support * score.evidence_support_denominator);
        return (
          <div className="recording-row" key={run.source}>
            <div>
              <h3>{run.title}</h3>
              <p>{score.statuses.complete}/{attempts} reports completed · {correct}/{attempts} correct root causes</p>
              <p>{supported}/{attempts} evidence-supported conclusions · {run.data.config.limits.output_tokens.toLocaleString("en-US")} output tokens per call</p>
              <RunDetails run={run} />
              <ArtifactLinks run={run} />
            </div>
          </div>
        );
      })}
      <a href={agentMethodology}>Follow-up results and reproduction</a>
    </section>
  );
}
