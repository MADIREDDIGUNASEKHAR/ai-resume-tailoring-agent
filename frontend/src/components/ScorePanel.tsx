import type { FabricationReport, RunState } from "../api";

type Category = Exclude<keyof FabricationReport, "passed">;
const CATEGORIES: [Category, string][] = [
  ["skills", "Skills"],
  ["names", "Names / employers"],
  ["degrees", "Degrees"],
  ["certifications", "Certifications"],
  ["dates", "Dates"],
  ["misattributed", "Skills moved to a job/project that never used them"],
];

function Chips({ items, tone }: { items: string[]; tone: "ok" | "warn" | "muted" }) {
  if (items.length === 0) return <span className="muted">none</span>;
  return (
    <span className="chips">
      {items.map((k) => (
        <span key={k} className={`chip ${tone}`}>
          {k}
        </span>
      ))}
    </span>
  );
}

export function ScorePanel({ run }: { run: RunState }) {
  const fb = run.score_feedback;
  const report = run.fabrication_report;
  const score = run.match_score ?? 0;
  const tone = score >= 75 ? "good" : score >= 50 ? "fair" : "poor";

  return (
    <div className="card score">
      <div className={`score-number ${tone}`}>
        {run.match_score ?? "–"}
        <span>/100</span>
      </div>
      <div className="score-body">
        <p className="muted">
          Keyword match after {run.revision_count} revision{run.revision_count === 1 ? "" : "s"}
          {fb && ` · ${fb.matched_keywords.length} of ${fb.matched_keywords.length + fb.missing_keywords.length} keywords`}
        </p>
        {fb && (
          <>
            <div>
              <strong>Missing but in your resume:</strong> <Chips items={fb.actionable_keywords} tone="warn" />
            </div>
            <div>
              <strong>Not in your resume (never added):</strong> <Chips items={fb.unsupported_keywords} tone="muted" />
            </div>
          </>
        )}
        {report && (
          <div className={`fabrication ${report.passed ? "passed" : "flagged"}`}>
            {report.passed ? (
              "✓ Fabrication check passed — nothing found that isn't in your original resume."
            ) : (
              <>
                ⚠ These items are not in your original resume. Review or edit before approving:
                {CATEGORIES.map(([key, label]) => {
                  const items = report[key];
                  return items.length ? (
                    <div key={key}>
                      {label}: <Chips items={items} tone="warn" />
                    </div>
                  ) : null;
                })}
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
