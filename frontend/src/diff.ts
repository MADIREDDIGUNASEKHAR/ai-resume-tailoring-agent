// Line-based LCS diff, aligned into side-by-side rows. Resumes are short
// (tens of lines), so the O(n*m) table is fine and avoids a dependency.

export type Side = { text: string; kind: "same" | "removed" | "added" } | null;
export interface DiffRow {
  left: Side;
  right: Side;
}

const clean = (text: string) => text.split(/\r?\n/).map((l) => l.trimEnd()).filter((l) => l.trim() !== "");
const key = (line: string) => line.trim().replace(/\s+/g, " ").toLowerCase();

export function diffLines(original: string, tailored: string): DiffRow[] {
  const a = clean(original);
  const b = clean(tailored);
  // lcs[i][j] = LCS length of a[i:] and b[j:]
  const lcs = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      lcs[i][j] = key(a[i]) === key(b[j]) ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    }
  }

  const rows: DiffRow[] = [];
  let removed: string[] = [];
  let added: string[] = [];
  const flush = () => {
    // Pair removed/added lines on the same row so changes sit side by side.
    for (let k = 0; k < Math.max(removed.length, added.length); k++) {
      rows.push({
        left: k < removed.length ? { text: removed[k], kind: "removed" } : null,
        right: k < added.length ? { text: added[k], kind: "added" } : null,
      });
    }
    removed = [];
    added = [];
  };

  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && key(a[i]) === key(b[j])) {
      flush();
      rows.push({ left: { text: a[i], kind: "same" }, right: { text: b[j], kind: "same" } });
      i++;
      j++;
    } else if (j < b.length && (i >= a.length || lcs[i][j + 1] >= lcs[i + 1][j])) {
      added.push(b[j++]);
    } else {
      removed.push(a[i++]);
    }
  }
  flush();
  return rows;
}
