import { useMemo } from "react";
import { diffLines, type Side } from "../diff";

function Cell({ side }: { side: Side }) {
  return <div className={`cell ${side ? side.kind : "empty"}`}>{side?.text ?? ""}</div>;
}

export function DiffView({ original, tailored }: { original: string; tailored: string }) {
  const rows = useMemo(() => diffLines(original, tailored), [original, tailored]);
  return (
    <div className="card">
      <h2>Original vs tailored</h2>
      <div className="diff">
        <div className="diff-head">Original</div>
        <div className="diff-head">Tailored</div>
        {rows.map((row, i) => (
          <div className="diff-row" key={i}>
            <Cell side={row.left} />
            <Cell side={row.right} />
          </div>
        ))}
      </div>
    </div>
  );
}
