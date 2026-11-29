import type { ReactNode } from "react";
import guide from "../../../Demo说明.md?raw";

function inline(text: string) {
  return text
    .split(/(\*\*[^*]+\*\*)/g)
    .map((part, index) =>
      part.startsWith("**") ? (
        <strong key={index}>{part.slice(2, -2)}</strong>
      ) : (
        part
      ),
    );
}

export function DemoGuide() {
  // Render the local guide directly so the document and the page stay in sync.
  const lines = guide.split(/\r?\n/);
  const blocks: ReactNode[] = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line || line.startsWith("# ")) continue;
    if (line.startsWith("## ")) {
      blocks.push(<h2 key={i}>{line.slice(3)}</h2>);
    } else if (line.startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(
          lines[i]
            .trim()
            .slice(1, -1)
            .split("|")
            .map((cell) => cell.trim()),
        );
        i++;
      }
      i--;
      blocks.push(
        <div className="guide-table" key={i}>
          <table aria-label="不同阶段操作权限">
            <thead>
              <tr>
                {rows[0].map((cell, index) => (
                  <th key={index} scope="col">
                    {inline(cell)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.slice(2).map((row, index) => (
                <tr key={index}>
                  {row.map((cell, column) => (
                    <td key={column}>{inline(cell)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
    } else if (/^(?:- |\d+\. )/.test(line)) {
      const ordered = /^\d+\. /.test(line);
      const pattern = ordered ? /^\d+\. / : /^- /;
      const items: ReactNode[] = [];
      while (i < lines.length && pattern.test(lines[i].trim())) {
        items.push(
          <li key={i}>{inline(lines[i].trim().replace(pattern, ""))}</li>,
        );
        i++;
      }
      i--;
      blocks.push(
        ordered ? <ol key={i}>{items}</ol> : <ul key={i}>{items}</ul>,
      );
    } else {
      blocks.push(<p key={i}>{inline(line)}</p>);
    }
  }
  return (
    <article className="demo-guide" aria-label="Demo 演示说明">
      {blocks}
    </article>
  );
}
