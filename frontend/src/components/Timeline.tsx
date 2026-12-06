import type { ProgressEvent, RunStatus } from "../api";

const STAGES = [
  { node: "analyze_job", label: "Analyze" },
  { node: "tailor_resume", label: "Tailor" },
  { node: "score_match", label: "Score" },
  { node: "revise_resume", label: "Revise" },
  { node: "fabrication_check", label: "Check" },
] as const;

function describe(e: ProgressEvent): string {
  if (e.type === "awaiting_approval") return "Paused — waiting for your review";
  if (e.type === "status") return `Run ${e.status?.replace("_", " ")}`;
  if (e.error) return `${e.node} failed: ${e.error}`;
  switch (e.node) {
    case "analyze_job":
      return "Analyzed the job description";
    case "tailor_resume":
      return "Drafted a tailored resume";
    case "score_match":
      return `Keyword match score: ${e.match_score}`;
    case "revise_resume":
      return `Revision ${e.revision_count}`;
    case "fabrication_check":
      return e.fabrication_passed ? "Fabrication check passed" : "Fabrication check flagged items";
    case "human_approval":
      return e.approved ? "Approved" : "Rejected";
    case "save_docx":
      return "Saved DOCX";
    case "send_email":
      return e.email_status ?? "Email step done";
    default:
      return e.node ?? e.type;
  }
}

export function Timeline({ events, status }: { events: ProgressEvent[]; status: RunStatus | null }) {
  const nodeEvents = events.filter((e) => e.type === "node");
  const last = nodeEvents[nodeEvents.length - 1]?.node;

  return (
    <div className="card">
      <h2>Progress {status === "running" && <span className="spinner" aria-label="running" />}</h2>
      <ol className="stages">
        {STAGES.map(({ node, label }) => {
          const hits = nodeEvents.filter((e) => e.node === node);
          const state = hits.length === 0 ? "pending" : node === last && status === "running" ? "active" : "done";
          const latest = hits[hits.length - 1];
          let detail = "";
          if (node === "score_match" && latest?.match_score !== undefined) detail = String(latest.match_score);
          if (node === "revise_resume" && hits.length) detail = `×${hits.length}`;
          if (node === "fabrication_check" && latest) detail = latest.fabrication_passed ? "✓" : "⚠";
          return (
            <li key={node} className={`stage ${state}`}>
              <span className="dot" />
              {label}
              {detail && <span className="detail">{detail}</span>}
            </li>
          );
        })}
      </ol>
      <ul className="log">
        {events.map((e) => (
          <li key={e.seq} className={e.error ? "error" : ""}>
            {describe(e)}
          </li>
        ))}
      </ul>
    </div>
  );
}
