"use client";
import { type ReactNode, useId, useLayoutEffect, useRef, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  BookOpen,
  Check,
  ChevronLeft,
  CircleAlert,
  Compass,
  FileSearch,
  ImageIcon,
  ListTree,
  ScanEye,
  Table2,
  X,
} from "lucide-react";
import { API, BASE_PATH, faNumber } from "./api";
import { formatAnswerMarkdown } from "./answer-markdown";
import { ChunkPopup } from "./chat-popups";
import { Spinner } from "./ui";

export const researchHistoryEnabled = process.env.NEXT_PUBLIC_RESEARCH_HISTORY === "true";

export type ResearchEntry = {
  id: string;
  kind: string;
  title: string;
  detail: string;
  public_update?: string;
  evidence_quote?: string;
  query?: string;
  state: "running" | "complete" | "limited" | "error" | "stopped";
  started_at: string;
  elapsed_ms?: number;
  sources?: any[];
  document_count?: number;
  documents?: { document_id: string; title: string; filename: string }[];
  assets?: any[];
};

export function ResearchIcon({
  kind,
  running = false,
}: {
  kind: string;
  running?: boolean;
}) {
  const Icon =
    kind === "vision"
      ? ScanEye
      : kind === "table"
        ? Table2
        : kind === "figure"
          ? ImageIcon
          : kind === "files" || kind === "chunks"
            ? FileSearch
            : kind === "finding"
              ? BookOpen
              : Compass;
  return (
    <span
      className={"research-icon" + (running ? " research-icon-active" : "")}
    >
      <Icon size={17} />
    </span>
  );
}

const states = {
  running: "در حال اجرا",
  complete: "انجام شد",
  limited: "نیازمند شواهد بیشتر",
  error: "ناموفق",
  stopped: "متوقف شد",
};

const researchDuration = new Intl.NumberFormat("fa-IR", {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
});

function formatResearchNumbers(text: string) {
  if (text.startsWith("مقدار عین منبع:")) return text;
  return text
    .replace(
      /(?<![\p{L}\p{N}_.:/,٬-])\d+(?:[,٬]\d{3})*(?=\s+(?:فایل|سند|بخش|قطعه|نتیجه|گزینه|تصویر|شکل|جدول|ردیف|منبع|صفحه|مرحله|مورد|نمودار|نقشه)(?:\u200c?ها(?:ی)?)?(?![\p{L}\p{N}\u200c_-]))/gu,
      faNumber,
    )
    .replace(
      /(?<![\p{L}\p{N}\u200c])(?:تعداد کل ردیف‌ها\s*:|صفحهٔ?|ردیف|مرحلهٔ?)\s+\d+(?:[,٬]\d{3})*(?![\p{L}\p{N}_:/-]|[.,٬]\d)/gu,
      faNumber,
    );
}

function ResearchDisclosure() {
  return (
    <ChevronLeft
      className="research-disclosure"
      size={14}
      aria-hidden="true"
    />
  );
}

function VisionReading({ text, markdown = false }: { text: string; markdown?: boolean }) {
  const preview = text.trim().replace(/\s+/g, " ");
  return (
    <details className="research-vision">
      <summary>
        <span className="research-vision-label">
          <ResearchDisclosure />
          نتیجه بررسی تصویر توسط بینایی ماشینی
        </span>
        <span className="research-vision-preview" dir="auto">
          {preview.length > 140 ? preview.slice(0, 140) + "…" : preview}
        </span>
      </summary>
      {markdown ? (
        <div className="markdown" dir="auto">
          <Markdown remarkPlugins={[remarkGfm]}>
            {formatAnswerMarkdown(text, false)}
          </Markdown>
        </div>
      ) : (
        <p className="research-detail" dir="auto">{text}</p>
      )}
    </details>
  );
}

function ResearchList({
  label,
  count,
  icon,
  children,
}: {
  label: string;
  count: number;
  icon: ReactNode;
  children: ReactNode;
}) {
  return (
    <details className="research-documents">
      <summary>
        <ResearchDisclosure />
        {icon}
        <span className="research-document-label">{label}</span>
        <span className="research-document-count">{faNumber(count)}</span>
      </summary>
      <div className="research-document-list">{children}</div>
    </details>
  );
}

export function ResearchProgress({
  entries,
  busy,
  status,
  hasAnswerText,
}: {
  entries: ResearchEntry[];
  busy: boolean;
  status: string;
  hasAnswerText: boolean;
}) {
  if (!busy) return null;
  const writing = hasAnswerText || entries.some((entry) => entry.kind === "answer");
  const findings = writing ? [] : entries.filter((entry) =>
    entry.state === "complete" && entry.detail &&
    (entry.kind === "vision" || entry.kind === "finding"),
  ).slice(-2);
  const updates = new Map<string, string>();
  for (const entry of writing ? [] : entries) {
    if (entry.public_update) updates.set(entry.public_update, entry.id);
    else if (entry.state === "complete") {
      if (entry.kind === "vision") {
        const title = entry.assets?.[0]?.title;
        const update = title
          ? `تصویر «${title.slice(0, 100)}» برای تطبیق با پرسش بررسی شد.`
          : "محتوای یک تصویر برای تطبیق با پرسش بررسی شد.";
        updates.set(update, entry.id);
      } else if (
        ["files", "chunks", "review", "assets", "table", "figure"].includes(
          entry.kind,
        ) && entry.detail
      ) {
        updates.set(entry.detail, entry.id);
      }
    } else if (
      entry.kind === "vision" &&
      ["limited", "error"].includes(entry.state)
    ) {
      updates.set("بررسی یک تصویر به نتیجهٔ قابل استناد نرسید.", entry.id);
    }
  }
  return (
    <div className="research-progress" dir="rtl">
      {updates.size > 0 && (
        <div
          className="research-updates"
          aria-live="polite"
          aria-relevant="additions"
        >
          {[...updates].slice(-4).map(([update, id]) => (
            <p key={id} className="research-update" dir="auto">
              {formatResearchNumbers(update)}
            </p>
          ))}
        </div>
      )}
      {findings.length > 0 && (
        <section className="research-findings" aria-label="یافته‌های موقت" aria-live="polite">
          <strong>یافته‌های موقت</strong>
          {findings.map((entry) => (
            <div key={entry.id} className="research-finding">
              {entry.kind === "vision" ? (
                <VisionReading text={entry.detail} markdown />
              ) : (
                <div className="markdown" dir="auto">
                  <Markdown remarkPlugins={[remarkGfm]}>
                    {formatAnswerMarkdown(entry.detail, false)}
                  </Markdown>
                </div>
              )}
            </div>
          ))}
        </section>
      )}
      <div className="stream-status" role="status">
        <Spinner size={16} />
        <span>{formatResearchNumbers(status) || "در حال آماده‌سازی پاسخ…"}</span>
      </div>
    </div>
  );
}

export function ResearchHistory({
  entries,
  busy,
  status,
  onClose,
}: {
  entries: ResearchEntry[];
  busy: boolean;
  status?: string;
  onClose: () => void;
}) {
  const [selectedSource, setSelectedSource] = useState<any>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const sourceTrigger = useRef<HTMLButtonElement>(null);
  const timeline = useRef<HTMLDivElement>(null);
  const previousScrollEnd = useRef(0);
  const wasBusy = useRef(false);
  const heading = useId();
  useLayoutEffect(() => {
    closeButton.current?.focus({ preventScroll: true });
  }, []);
  useLayoutEffect(() => {
    if (!selectedSource && sourceTrigger.current) {
      sourceTrigger.current.focus({ preventScroll: true });
      sourceTrigger.current = null;
    }
  }, [selectedSource]);
  useLayoutEffect(() => {
    const list = timeline.current;
    if (list) {
      const scrollEnd = list.scrollHeight - list.clientHeight;
      if (
        (busy || wasBusy.current) &&
        list.scrollTop >= previousScrollEnd.current - 32
      ) {
        list.scrollTop = scrollEnd;
      }
      previousScrollEnd.current = scrollEnd;
    }
    wasBusy.current = busy;
  }, [busy, entries]);
  return (
    <>
      <div
        id="research-panel"
        className="research-panel"
        role="dialog"
        aria-labelledby={heading}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            onClose();
          }
        }}
      >
        <div className="research-panel-inner" dir="rtl">
          <header className="research-panel-header">
            <div className="research-panel-heading">
              <span className="research-panel-heading-icon" aria-hidden="true">
                <ListTree size={17} />
              </span>
              <h2 id={heading}>روند بررسی این پاسخ</h2>
            </div>
            <button
              ref={closeButton}
              className="icon-button"
              aria-label="بستن روند بررسی"
              onClick={onClose}
            >
              <X size={20} />
            </button>
          </header>
          <div
            className="research-timeline"
            ref={timeline}
            onScroll={({ currentTarget: list }) => {
              previousScrollEnd.current =
                list.scrollHeight - list.clientHeight;
            }}
          >
            {entries.map((entry) => (
              <section
                className={"research-step research-step-" + entry.state}
                key={entry.id}
              >
                <div className="research-step-heading">
                  <ResearchIcon
                    kind={entry.kind}
                    running={busy && entry.state === "running"}
                  />
                  <strong>{entry.title}</strong>
                  <span className="research-step-state">
                    {busy && entry.state === "running" ? (
                      <span className="research-activity-dot" aria-hidden="true" />
                    ) : entry.state === "complete" ? (
                      <Check size={13} />
                    ) : (
                      <CircleAlert size={13} />
                    )}
                    {entry.state === "running" && !busy
                      ? status === "error"
                        ? "ناموفق"
                        : "متوقف شد"
                      : states[entry.state]}
                  </span>
                </div>
                <div className="research-step-meta">
                  <time dateTime={entry.started_at}>
                    {new Intl.DateTimeFormat("fa-IR", {
                      hour: "2-digit",
                      minute: "2-digit",
                      second: "2-digit",
                    }).format(new Date(entry.started_at))}
                  </time>
                  {entry.elapsed_ms != null && (
                    <span>
                      {researchDuration.format(entry.elapsed_ms / 1000)} ثانیه
                    </span>
                  )}
                </div>
                {entry.detail && (
                  entry.kind === "vision" ? <VisionReading text={entry.detail} /> : (
                    <p className="research-detail" dir="auto">
                      {entry.kind === "finding" ? entry.detail : formatResearchNumbers(entry.detail)}
                    </p>
                  )
                )}
                {entry.public_update && (
                  <p className="research-update" dir="auto">
                    {formatResearchNumbers(entry.public_update)}
                  </p>
                )}
                {entry.query && (
                  <details className="research-query">
                    <summary>
                      <ResearchDisclosure />
                      عبارت جست‌وجو
                    </summary>
                    <p dir="auto">{entry.query}</p>
                  </details>
                )}
                {entry.evidence_quote &&
                  entry.evidence_quote !== entry.detail && (
                    <blockquote className="research-quote" dir="auto">
                      {entry.evidence_quote}
                    </blockquote>
                  )}
                {!!entry.documents?.length && (
                  <ResearchList
                    label="فایل‌های انتخاب‌شده"
                    count={entry.document_count ?? entry.documents.length}
                    icon={<FileSearch size={14} aria-hidden="true" />}
                  >
                    {entry.documents.map((doc) => (
                      <details
                        className="research-file"
                        key={doc.document_id}
                      >
                        <summary>
                          <ResearchDisclosure />
                          <FileSearch size={14} aria-hidden="true" />
                          <strong dir="auto">
                            {doc.title || doc.filename}
                          </strong>
                        </summary>
                        <div className="research-file-meta">
                          <small dir="auto">{doc.filename}</small>
                        </div>
                      </details>
                    ))}
                    {entry.document_count != null &&
                      entry.document_count > entry.documents.length && (
                        <p className="research-document-note">
                          نمایش {faNumber(entry.documents.length)} فایل از{" "}
                          {faNumber(entry.document_count)} فایل انتخاب‌شده
                        </p>
                      )}
                  </ResearchList>
                )}
                {!!entry.sources?.length && (
                  <ResearchList
                    label="بخش‌های مرتبط"
                    count={entry.sources.length}
                    icon={<BookOpen size={14} aria-hidden="true" />}
                  >
                    {entry.sources.map((source) => (
                      <button
                        className="research-source"
                        key={source.chunk_id || source.number}
                        onClick={(event) => {
                          sourceTrigger.current = event.currentTarget;
                          setSelectedSource(source);
                        }}
                      >
                        <BookOpen size={14} aria-hidden="true" />
                        <span dir="auto">
                          [{faNumber(source.number)}] {source.source_title || source.title}
                          {source.page
                            ? " · صفحه " + faNumber(source.page)
                            : ""}
                        </span>
                      </button>
                    ))}
                  </ResearchList>
                )}
                {!!entry.assets?.length && (
                  <ResearchList
                    label={
                      entry.kind === "table"
                        ? "جدول‌ها"
                        : ["vision", "figure"].includes(entry.kind)
                          ? "شکل‌ها"
                          : "شکل‌ها و جدول‌ها"
                    }
                    count={entry.assets.length}
                    icon={<BookOpen size={14} aria-hidden="true" />}
                  >
                    {entry.assets.map((asset, index) => (
                      <details className="research-file" key={index}>
                        <summary>
                          <ResearchDisclosure />
                          <BookOpen size={14} aria-hidden="true" />
                          <strong dir="auto">
                            {asset.title}
                            {asset.page
                              ? " · صفحه " + faNumber(asset.page)
                              : ""}
                          </strong>
                        </summary>
                        <div className="research-file-meta">
                          <span dir="auto">
                            {asset.source && asset.source !== asset.title && (
                              <small>{asset.source}</small>
                            )}
                            {asset.header && (
                              <small>
                                {asset.header}
                                {asset.row_index != null
                                  ? " · ردیف " + faNumber(asset.row_index + 1)
                                  : ""}
                              </small>
                            )}
                          </span>
                          {asset.reference &&
                            ["vision", "figure", "table"].includes(
                              entry.kind,
                            ) && (
                              <a
                                target="_blank"
                                rel="noreferrer"
                                href={
                                  entry.kind === "table"
                                    ? BASE_PATH +
                                      "/assets/table/?ref=" +
                                      encodeURIComponent(asset.reference)
                                    : API +
                                      "/api/assets/" +
                                      encodeURIComponent(asset.reference) +
                                      "/image"
                                }
                              >
                                مشاهده منبع
                              </a>
                            )}
                        </div>
                      </details>
                    ))}
                  </ResearchList>
                )}
              </section>
            ))}
          </div>
        </div>
      </div>
      {selectedSource && (
        <ChunkPopup source={selectedSource} onClose={() => setSelectedSource(null)} />
      )}
    </>
  );
}
