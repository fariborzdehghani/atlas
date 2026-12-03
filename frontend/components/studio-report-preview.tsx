"use client";

import { useEffect, useState, type ReactNode } from "react";
import { api } from "./api";
import { Spinner } from "./ui";

type ReportBlock =
  | { kind: "title" | "heading" | "paragraph" | "caption" | "callout"; text: string }
  | { kind: "table"; rows: string[][] }
  | { kind: "figure"; src: string; alt: string };

type ReportDocument = { language: string; blocks: ReportBlock[] };

export function ReportPreview({ jobId, fallback }: { jobId: string; fallback?: ReactNode }) {
  const [document, setDocument] = useState<ReportDocument | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    api<ReportDocument>("/studio/" + encodeURIComponent(jobId) + "/report-preview", { signal: controller.signal })
      .then((result) => {
        if (!Array.isArray(result.blocks) || !result.blocks.length) throw new Error("Empty report preview");
        if (!controller.signal.aborted) setDocument(result);
      })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [jobId]);

  if (failed) return fallback ?? <p className="studio-review-note">پیش‌نمایش گزارش در دسترس نیست.</p>;
  if (!document) return <p className="studio-preview-loading" role="status"><Spinner /> در حال بارگذاری پیش‌نمایش گزارش…</p>;

  return (
    <div className="studio-preview studio-report-viewer" role="region" aria-label="پیش‌نمایش گزارش" tabIndex={0}>
      <article className="studio-report-paper" lang={document.language} dir={document.language.startsWith("fa") ? "rtl" : "ltr"}>
        {document.blocks.map((block, index) => {
          if (block.kind === "table") {
            const [head, ...rows] = block.rows;
            return (
              <div key={index} className="studio-draft-table" tabIndex={0}>
                <table>
                  <thead><tr>{head.map((cell, col) => <th key={col} scope="col" dir="auto">{cell}</th>)}</tr></thead>
                  <tbody>{rows.map((row, line) => <tr key={line}>{row.map((cell, col) => <td key={col} dir="auto">{cell}</td>)}</tr>)}</tbody>
                </table>
              </div>
            );
          }
          if (block.kind === "figure") {
            return (
              <figure key={index}>
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={block.src} alt={block.alt} loading="lazy" />
              </figure>
            );
          }
          const Tag = block.kind === "title" ? "h4" : block.kind === "heading" ? "h5" : "p";
          return <Tag key={index} data-block={block.kind}>{block.text}</Tag>;
        })}
      </article>
    </div>
  );
}
