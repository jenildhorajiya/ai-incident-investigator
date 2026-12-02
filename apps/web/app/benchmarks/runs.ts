import original from "../../../../evals/incidents/heldout-73-paid-v1/results.json";
import paid from "../../../../evals/incidents/heldout-73-paid-v2/results.json";
import rules from "../../../../evals/incidents/heldout-73-v1/results.json";
import pairedOriginal from "../../../../evals/incidents/heldout-73-agent-paired-v2/results.json";
import higherOutput from "../../../../evals/incidents/heldout-107-agent-output-5200-v1/results.json";

export const repository = "https://github.com/jenildhorajiya/ai-incident-investigator";
export const methodology = `${repository}/blob/b814069c6f098a754b397118ff1fd56439beb348/docs/phase-6.md`;
export const agentMethodology = `${repository}/blob/03e1ecf6fc691d2cd867ab8ba36d8ccd6be491aa/docs/agent-quality.md`;
export const strategies = {
  rules: "Rules baseline",
  "single-pass": "Single pass",
  agent: "LangGraph agent",
} as const;

const updatedReference = {
  data: paid, title: "Rules and Single Pass results", source: "heldout-73-paid-v2",
  revision: "bc400ddadcd08b6233a22dfec91f69ddb3047f1c",
} as const;
const originalReference = {
  data: original, title: "Original Rules and Single Pass results", source: "heldout-73-paid-v1",
  revision: "5787b2a6d0509ea1da7a93c7943b132d2ed3c0d9",
} as const;
const freshAgent = {
  data: higherOutput, title: "LangGraph on fresh captures", source: "heldout-107-agent-output-5200-v1",
  revision: "03e1ecf6fc691d2cd867ab8ba36d8ccd6be491aa",
} as const;
const originalAgent = {
  data: pairedOriginal, title: "LangGraph rerun on original captures", source: "heldout-73-agent-paired-v2",
  revision: "1279d6fcb1ccc7c4f355e964494c45e7a01ab2bb",
} as const;
const repeatedRules = {
  data: rules, title: "Repeated rules results", source: "heldout-73-v1",
  revision: "5787b2a6d0509ea1da7a93c7943b132d2ed3c0d9",
} as const;

export const latest = {
  id: "model-comparison",
  title: "Model comparison",
  note: "Rules and Single Pass were measured on the original captures. LangGraph was measured on fresh captures with the same six fault templates. The different captures and settings limit direct comparison between rows.",
  rows: { rules: updatedReference, "single-pass": updatedReference, agent: freshAgent },
} as const;

export const comparisons = [
  latest,
  {
    id: "original-model-comparison",
    title: "Original model comparison",
    note: "All three strategies used the original seed-73 captures. The LangGraph row came from a later rerun with paired baseline and incident telemetry. The Single Pass row came from the initial 900-token evaluation.",
    rows: { rules: originalReference, "single-pass": originalReference, agent: originalAgent },
  },
  {
    id: "repeated-rules-baseline",
    title: "Repeated rules baseline",
    note: "This run measured the rules baseline twice on each scenario.",
    rows: { rules: repeatedRules },
  },
] as const;

export type Strategy = keyof typeof strategies;
export type BenchmarkRun = typeof updatedReference | typeof originalReference | typeof freshAgent | typeof originalAgent | typeof repeatedRules;
export type Comparison = (typeof comparisons)[number];

export function comparisonRows(comparison: Comparison) {
  return Object.entries(comparison.rows) as [Strategy, BenchmarkRun][];
}

export function percent(value: number | null) {
  return value === null ? "—" : `${(value * 100).toFixed(value * 100 % 1 ? 1 : 0)}%`;
}
