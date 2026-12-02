import Link from "next/link";
import { HealthCheck } from "./components/health-check";
import { featured, recordings } from "./components/recordings";
import { ServiceChart } from "./components/services";

export default function Home() {
  return (
    <>
      <header className="page-heading">
        <h1>AI Incident Investigator</h1>
      </header>
      <div className="overview-grid">
        <div className="stack">
          <section className="panel" aria-labelledby="recordings-title">
            <div className="panel-heading">
              <h2 id="recordings-title">Recent recordings</h2>
              <Link href="/incidents">Browse recordings</Link>
            </div>
            {recordings.map((recording) => <div className="recording-row" key={recording.id}>
              <div>
                <h3><Link href={`/incidents/${recording.id}`}>{recording.title}</Link></h3>
                <p className="muted">{recording.summary}</p>
              </div>
              <time className="metadata" dateTime={recording.recorded_at}>
                {recording.recorded_at.slice(0, 10)} UTC
              </time>
            </div>)}
          </section>
          <ServiceChart comparison={featured.comparison} recordingTitle={featured.title} />
        </div>
        <div className="overview-side stack">
          <section className="panel" aria-labelledby="health-title">
            <h2 id="health-title">API status</h2>
            <p className="muted">Checks whether the backend responds to its health endpoint.</p>
            <HealthCheck />
          </section>
          <section className="panel" aria-labelledby="evaluation-title">
            <h2 id="evaluation-title">Evaluation</h2>
            <p className="muted">Completion rates, root-cause accuracy, and cost on held-out scenarios.</p>
            <Link href="/benchmarks">View benchmark results</Link>
          </section>
        </div>
      </div>
    </>
  );
}
