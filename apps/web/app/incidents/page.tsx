import Link from "next/link";
import { recordings } from "../components/recordings";

export const metadata = { title: "Recorded incidents" };

export default function Incidents() {
  return (
    <>
      <header className="page-heading">
        <h1>Recorded incidents</h1>
        <p>Inspect captured telemetry and stored reports without an OpenAI key.</p>
      </header>
      <div className="stack">
        {recordings.map((recording) => (
          <article className="panel" key={recording.id}>
            <div className="panel-heading">
              <h2>{recording.title}</h2>
              <span className="tag">Checkout</span>
            </div>
            <p>{recording.summary}</p>
            <p className="metadata">Captured <time dateTime={recording.recorded_at}>{recording.recorded_at.slice(0, 10)} UTC</time></p>
            <Link className="button secondary" href={`/incidents/${recording.id}`}>Open recording</Link>
          </article>
        ))}
      </div>
    </>
  );
}
