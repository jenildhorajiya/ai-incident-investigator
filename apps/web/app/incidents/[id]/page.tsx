import Link from "next/link";
import { notFound } from "next/navigation";
import { recordings } from "../../components/recordings";
import { EvidenceList, Execution, Report } from "../../components/report";
import { ServiceChart } from "../../components/services";

export const dynamicParams = false;
export const metadata = { title: "Checkout recording" };

export function generateStaticParams() {
  return recordings.map(({ id }) => ({ id }));
}

export default async function Incident({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const recording = recordings.find((item) => item.id === id);
  if (!recording) notFound();
  return (
    <>
      <header className="page-heading">
        <Link href="/incidents">← Recorded incidents</Link>
        <h1>{recording.title}</h1>
        <p>{recording.question}</p>
        <p className="metadata">Model <code>{recording.model}</code> · Stored run <code>{recording.investigation_id}</code></p>
      </header>
      <nav className="section-nav" aria-label="On this recording">
        <a href="#report">Report</a><a href="#telemetry">Latency</a>
        <a href="#evidence">Evidence</a><a href="#execution">Execution trace</a>
      </nav>
      <div className="stack">
        <Report run={recording.run} />
        <ServiceChart comparison={recording.comparison} />
        <EvidenceList rows={recording.run.evidence} />
        <Execution events={recording.events} />
      </div>
    </>
  );
}
