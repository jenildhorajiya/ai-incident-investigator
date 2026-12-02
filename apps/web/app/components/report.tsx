import type { Claim, Evidence, Progress, Run } from "./contracts";

export function quantity(row: Evidence) {
  if (row.value === null) return null;
  return row.unit === "seconds"
    ? `${(row.value * 1000).toLocaleString("en-US", { maximumFractionDigits: 2 })} ms`
    : `${row.value.toLocaleString("en-US", { maximumFractionDigits: 2 })} ${row.unit ?? ""}`;
}

const failureMessages: Record<string, string> = {
  worker_deadline: "The worker did not finish before the investigation deadline.",
  worker_failure: "The worker stopped before it could complete the investigation.",
  invalid_tool_scope: "The proposed tool call exceeded the permitted scope.",
  invalid_evidence_citation: "The report could not be verified against the collected evidence.",
  insufficient_evidence: "The investigation did not collect enough evidence to support a conclusion.",
  output_limit: "The model reached its output limit before completing the report.",
  model_output_limit: "The model reached its output limit before completing the report.",
  model_output_limited: "The model reached its output limit before completing the report.",
  budget_exhausted: "The investigation used its configured budget.",
};

function CitedClaim({ claim, source }: { claim: Claim; source: Run["evidence"] }) {
  return (
    <div className="claim">
      <p>{claim.statement}</p>
      <div className="citations">
        {claim.evidence_ids.map((id) => {
          const row = source.find((item) => item.id === id);
          return row && (
            <a className="citation" key={id} href={`#evidence-${id}`}>
              {row.service} · {row.kind}
            </a>
          );
        })}
      </div>
    </div>
  );
}

export function Report({ run }: { run: Run }) {
  const report = run.report;
  if (report === null) return null;
  const reason = report.reason;
  return (
    <section className="panel report" aria-labelledby="report-title" id="report">
      <div className="panel-heading">
        <h2 id="report-title">Investigation report</h2>
        <span className={`tag ${report.status === "complete" ? "positive" : "warning"}`}>
          {report.status === "complete" ? "Complete" : "Incomplete"}
        </span>
      </div>
      {reason && <p>{failureMessages[reason] ?? `Investigation ended · ${reason.replaceAll("_", " ")}.`}</p>}
      {report.conclusion && (
        <div className="conclusion">
          <h3>Conclusion</h3>
          <CitedClaim claim={report.conclusion} source={run.evidence} />
        </div>
      )}
      {report.findings.length > 0 && (
        <>
          <h3>Findings</h3>
          {report.findings.map((claim, index) => (
            <CitedClaim key={index} claim={claim} source={run.evidence} />
          ))}
        </>
      )}
      {report.uncertainties.length > 0 && (
        <>
          <h3>Uncertainties</h3>
          <ul className="bullets">
            {report.uncertainties.map((value, index) => <li key={index}>{value}</li>)}
          </ul>
        </>
      )}
    </section>
  );
}

export function EvidenceList({ rows }: { rows: Evidence[] }) {
  if (rows.length === 0) return null;
  return (
    <section className="panel" aria-labelledby="evidence-title" id="evidence">
      <h2 id="evidence-title">Cited evidence and telemetry</h2>
      <div className="evidence-list">
        {rows.map((row) => (
          <article className="evidence-row" key={row.id} id={`evidence-${row.id}`} tabIndex={-1}>
            <div className="panel-heading">
              <h3>{row.service} <span className="muted">· {row.label}</span></h3>
              {row.value !== null && <strong>{quantity(row)}</strong>}
            </div>
            <p className="metadata">{row.source} <span>·</span> {row.kind} <span>·</span> Evidence <code>{row.id}</code></p>
            {row.artifact && <p className="metadata">Capture artifact <code>{row.artifact}</code></p>}
            {row.trace_id && <p className="metadata">Trace <code>{row.trace_id}</code></p>}
            {row.span_id && <p className="metadata">Span <code>{row.span_id}</code>{row.parent_span_id && <> · Parent <code>{row.parent_span_id}</code></>}</p>}
          </article>
        ))}
      </div>
    </section>
  );
}

export function Execution({ events }: { events: Progress[] }) {
  return (
    <section className="panel" aria-labelledby="execution-title" id="execution">
      <div className="panel-heading">
        <h2 id="execution-title">Execution trace</h2>
        <span className="tag">{events.length} {events.length === 1 ? "event" : "events"}</span>
      </div>
      <details>
        <summary>View event timeline</summary>
        <ol className="event-list" aria-label="Event timeline">
          {events.map((event) => (
            <li key={event.sequence} data-sequence={event.sequence}>
              <span className="mono muted">{String(event.sequence).padStart(2, "0")}</span>
              <div>
                <strong>{event.kind.replaceAll("_", " ")}</strong>
                <span> · {event.stage}{event.tool ? ` · ${event.tool}` : ""}</span>
                {event.issue && <div className="muted">{event.issue.replaceAll("_", " ")}</div>}
                {event.trace_ids.map((id) => <div className="metadata" key={id}>Trace <code>{id}</code></div>)}
                {event.evidence_ids.length > 0 && <div className="citations">
                  {event.evidence_ids.map((id) => <a key={id} href={`#evidence-${id}`} className="citation">Evidence {id.slice(0, 8)}</a>)}
                </div>}
              </div>
              <div className="event-usage">
                {event.duration_ms !== null && <div>{event.duration_ms} ms</div>}
                {event.tokens !== null && <div>{event.tokens.toLocaleString("en-US")} tokens</div>}
                {event.estimated_cost_nanos !== null && <div>${(event.estimated_cost_nanos / 1e9).toFixed(6)}</div>}
              </div>
            </li>
          ))}
        </ol>
      </details>
    </section>
  );
}
