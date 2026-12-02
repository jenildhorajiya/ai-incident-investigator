import type { Evidence } from "./contracts";
import { quantity } from "./report";

type Comparison = Evidence & { window: string };

export function ServiceChart({ comparison, recordingTitle }: { comparison: Comparison[]; recordingTitle: string }) {
  const services = [...new Set(comparison.map((entry) => entry.service))];
  const max = Math.max(0.001, ...comparison.map((entry) => entry.value ?? 0));
  return (
    <section className="panel" aria-labelledby="latency-title" id="telemetry">
      <div className="panel-heading">
        <h2 id="latency-title">Checkout latency by service</h2>
        <span className="tag">Prometheus</span>
      </div>
      <p className="muted">Mean request duration for {recordingTitle}, from recorded Prometheus counters.</p>
      {!comparison.some((row) => row.window === "baseline") && (
        <p className="muted">Prometheus captured too few samples in this recording’s baseline window to calculate mean latency. The incident measurements are shown below.</p>
      )}
      <table className="chart">
        <caption className="sr-only">Recorded mean request duration in milliseconds</caption>
        <thead><tr><th scope="col">Service</th><th scope="col">Baseline</th><th scope="col">Incident</th></tr></thead>
        <tbody>
          {services.map((service) => (
            <tr key={service}>
              <th scope="row">{service}</th>
              {["baseline", "incident"].map((window) => {
                const row = comparison.find((entry) => entry.service === service && entry.window === window);
                return (
                  <td key={window}>
                    <div>{row ? quantity(row) : "—"}</div>
                    {row?.value !== null && row?.value !== undefined && (
                      <div className="bar-track" aria-hidden="true">
                        <div className={`bar ${window}`} style={{ width: `${row.value / max * 100}%` }} />
                      </div>
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
