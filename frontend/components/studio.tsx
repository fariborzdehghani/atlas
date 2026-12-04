"use client";

import { useEffect, useState } from "react";
import * as Dropdown from "@radix-ui/react-dropdown-menu";
import {
  ChartNoAxesCombined,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Download,
  Expand,
  FileText,
  Minimize,
  Network,
  Pencil,
  Presentation,
  RotateCcw,
  Shapes,
  X,
} from "lucide-react";
import { api, apiResource, faNumber } from "./api";
import { ReportPreview } from "./studio-report-preview";
import { Spinner } from "./ui";

export const studioFormats = {
  slides: { label: "پاورپوینت", format: "PPTX", icon: Presentation },
  report: { label: "گزارش", format: "Word / PDF", icon: FileText },
  infographic: { label: "اینفوگرافیک", format: "SVG / PNG / PDF", icon: ChartNoAxesCombined },
  mindmap: { label: "نقشهٔ ذهنی", format: "HTML / SVG / PNG / PDF", icon: Network },
} as const;

export type StudioKind = keyof typeof studioFormats;
type StudioFile = { name: string; label: string; preview: boolean; download: boolean; template?: string };
const templateLabels: Record<string, string> = {
  cover: "جلد اصلی",
  hero_insight: "بینش اصلی",
  kpi_strip: "ردیف شاخص‌ها",
  mosaic: "موزاییک اطلاعاتی",
  spotlight: "تمرکز بر موضوع",
  process_roadmap: "نقشهٔ راه فرایند",
  comparison_matrix: "جدول مقایسه",
  figure_focus: "تمرکز بر شکل یا نمودار",
  orbit_hub: "نقشهٔ مفهومی پیرامونی",
  ribbon_flow: "جریان مرحله‌ای",
  action_plan_board: "تابلوی برنامهٔ اقدام",
  risk_alert: "هشدار عملیاتی",
  checklist_audit: "چک‌لیست و ممیزی",
  magazine_editorial: "چیدمان مجله‌ای",
  radial: "نقشهٔ شعاعی",
  tree: "نقشهٔ درختی",
  cluster: "نقشهٔ خوشه‌ای",
  branching_journey: "مسیر شاخه‌دار",
  dashboard: "نمای مدیریتی",
  timeline: "خط زمانی",
  comparison: "مقایسه‌ای",
  process: "فرایندی",
  editorial: "روایی",
  executive_brief: "خلاصهٔ مدیریتی",
  technical: "گزارش فنی",
};
type StudioSource = { label: string; title: string; page: number | null };
type StudioDraft = {
  version: string;
  title: string;
  subtitle: string;
  language: "fa" | "en";
  cover: string[];
  sections: {
    title: string;
    lines: { text: string; role: "fact" | "proposal" | "description"; source: string }[];
    references: string[];
    figure?: { id: string; title: string };
    chart?: { label: string; heading: string; rows: [string, string][] };
  }[];
};
export type StudioRevisionTarget = {
  title: string;
  submit: (text: string) => Promise<void>;
};

export type StudioJob = {
  id: string;
  kind: StudioKind;
  model_id?: string;
  default_model_only?: boolean;
  status: "queued" | "processing" | "review" | "ready" | "error";
  phase: "queued" | "research" | "design" | "review" | "render" | "ready" | "error";
  title?: string;
  draft?: StudioDraft;
  feedback?: string[];
  can_restart?: boolean;
  error?: string;
  warning?: string;
  coverage_gaps?: string[];
  slide_count?: number;
  files?: StudioFile[];
  sources?: StudioSource[];
  progress?: {
    started_at: string;
    heartbeat_at: string;
    updates: { id: string; text: string; state: string }[];
  };
};

export function StudioPicker({
  value,
  onChange,
  disabled,
}: {
  value: StudioKind | null;
  onChange: (kind: StudioKind | null) => void;
  disabled: boolean;
}) {
  const chosen = value ? studioFormats[value] : null;
  const Icon = chosen?.icon ?? Shapes;
  return (
    <span className="studio-picker" data-kind={value || undefined}>
      <Dropdown.Root dir="rtl">
        <Dropdown.Trigger asChild>
          <button
            type="button"
            className="studio-trigger"
            disabled={disabled}
            aria-label={chosen ? "ساخت خروجی، " + chosen.label : "ساخت خروجی"}
            title="ساخت خروجی از این پیام"
          >
            <Icon size={16} aria-hidden="true" />
            <span>{chosen?.label ?? "ساخت خروجی"}</span>
            <ChevronDown size={13} aria-hidden="true" />
          </button>
        </Dropdown.Trigger>
        <Dropdown.Portal>
          <Dropdown.Content className="studio-menu" side="top" align="start" sideOffset={10} collisionPadding={10}>
            {(Object.keys(studioFormats) as StudioKind[]).map((kind) => {
              const item = studioFormats[kind];
              return (
                <Dropdown.Item
                  key={kind}
                  data-kind={kind}
                  className="studio-menu-item"
                  onSelect={() => onChange(kind)}
                >
                  <span className="studio-icon"><item.icon size={19} aria-hidden="true" /></span>
                  <strong>{item.label}</strong>
                  <small dir="ltr">{item.format}</small>
                </Dropdown.Item>
              );
            })}
          </Dropdown.Content>
        </Dropdown.Portal>
      </Dropdown.Root>
      {chosen && (
        <button type="button" className="studio-clear" onClick={() => onChange(null)} disabled={disabled}
          aria-label="حذف انتخاب ساخت خروجی" title="حذف انتخاب ساخت خروجی">
          <X size={15} />
        </button>
      )}
    </span>
  );
}

const phaseLabels: Record<StudioJob["phase"], string> = {
  queued: "در صف آماده‌سازی پیش‌نویس",
  research: "در حال بررسی منابع",
  design: "در حال طراحی محتوا",
  review: "پیش‌نویس آمادهٔ بررسی",
  render: "در حال ساخت فایل‌ها",
  ready: "آمادهٔ دانلود",
  error: "ساخت خروجی کامل نشد",
};

export function StudioTranscript({ job }: { job: StudioJob }) {
  const format = studioFormats[job.kind];
  return (
    <section className="studio-card" aria-label="خروجی استودیو">
      <strong>{job.title || format?.label || "خروجی استودیو"}</strong>
      <p>{phaseLabels[job.phase]}</p>
      {job.error && <p className="error-box">{job.error}</p>}
      {job.draft?.sections.map((section, index) => (
        <details key={index}>
          <summary>{section.title}</summary>
          {section.lines.map((line, i) => <p key={i} dir="auto">{line.text}</p>)}
        </details>
      ))}
    </section>
  );
}
const phaseHints = {
  queued: "درخواست ثبت شد؛ منتظر شروع پردازش.",
  research: "بررسی منابع شروع شده؛ منتظر نتیجهٔ مرحلهٔ جاری هستیم.",
  design: "در حال تنظیم محتوای مستند و چیدمان خروجی.",
  render: "در حال آماده‌سازی فایل‌ها و پیش‌نمایش خروجی.",
  review: "", ready: "", error: "",
};

function fileUrl(id: string, name: string) {
  return apiResource("/api/studio/" + encodeURIComponent(id) + "/files/" + encodeURIComponent(name));
}

function StudioProgress({ job }: { job: StudioJob }) {
  const [mountedAt] = useState(Date.now);
  const [clock, setClock] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setClock(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const started = Date.parse(job.progress?.started_at || "") || mountedAt;
  const heartbeat = Date.parse(job.progress?.heartbeat_at || "");
  const elapsed = Math.max(0, Math.floor((clock - started) / 1000));
  const age = heartbeat ? Math.max(0, Math.floor((clock - heartbeat) / 1000)) : null;
  return (
    <div className="studio-progress">
      <ol className="studio-progress-updates" aria-label="پیشرفت ساخت خروجی" aria-live="polite" aria-relevant="additions text">
        {!job.progress?.updates.length && <li><span aria-hidden="true" />{phaseHints[job.phase]}</li>}
        {job.progress?.updates.map((update) => (
          <li key={update.id} data-state={update.state}>
            <span aria-hidden="true" />
            {update.text.replace(/\d+/g, (value) => faNumber(value))}
          </li>
        ))}
      </ol>
      <div className="studio-progress-time" aria-live="off">
        <span role="timer">زمان سپری‌شده: {faNumber(elapsed)} ثانیه</span>
        {age !== null && <span>آخرین گزارش پردازش: {faNumber(age)} ثانیه پیش</span>}
      </div>
      {age !== null && age > 20 && (
        <p className="studio-progress-delayed" role="status">مدتی است گزارش تازه‌ای از پردازش نرسیده؛ در حال بررسی وضعیت.</p>
      )}
    </div>
  );
}

function DraftContent({ job, draft }: { job: StudioJob; draft: StudioDraft }) {
  const slides = job.kind === "slides";
  return (
    <div className="studio-draft" aria-label="محتوای پیش‌نویس">
      {job.feedback?.length ? (
        <details className="studio-draft-feedback">
          <summary>درخواست‌های اصلاح ({faNumber(job.feedback.length)})</summary>
          <ol>{job.feedback.map((text, index) => <li key={index} dir="auto">{text}</li>)}</ol>
        </details>
      ) : null}
      <div className="studio-draft-content" dir={draft.language === "fa" ? "rtl" : "ltr"}>
        {draft.subtitle && !draft.cover.length && <p dir="auto">{draft.subtitle}</p>}
        {draft.cover.length > 0 && (
          <details className="studio-draft-section" open>
            <summary><span>{draft.language === "fa" ? "اسلاید ۱" : "Slide 1"}</span>{draft.title}</summary>
            <ul>{draft.cover.map((text) => <li key={text} dir="auto">{text}</li>)}</ul>
          </details>
        )}
        {draft.sections.map((section, index) => {
          const page = index + (draft.cover.length ? 2 : 1);
          return (
            <details className="studio-draft-section" open={draft.sections.length <= 8 || index < 2} key={index}>
              <summary>
                {slides && <span>{draft.language === "fa" ? "اسلاید " + faNumber(page) : "Slide " + page}</span>}
                {section.title}
              </summary>
              {!!section.lines.length && (
                <ul>{section.lines.map((line, i) => (
                  <li key={i} dir="auto">
                    {line.role === "proposal" && (
                      <span className="studio-draft-proposal">{draft.language === "fa" ? "پیشنهاد" : "Proposal"} · </span>
                    )}
                    {line.text} {line.source && <small><bdi>[{line.source}]</bdi></small>}
                  </li>
                ))}</ul>
              )}
              {section.figure && (
                <figure className="studio-draft-figure">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={apiResource("/api/studio/" + encodeURIComponent(job.id) + "/draft/figures/" +
                    encodeURIComponent(section.figure.id) + "?version=" + encodeURIComponent(draft.version))}
                    alt={section.figure.title} loading="lazy" />
                  <figcaption dir="auto">{section.figure.title}</figcaption>
                </figure>
              )}
              {section.chart && (
                <div className="studio-draft-table">
                  <table>
                    <thead><tr><th scope="col">{section.chart.label}</th><th scope="col">{section.chart.heading}</th></tr></thead>
                    <tbody>{section.chart.rows.map(([label, value], i) => (
                      <tr key={i}><td dir="auto">{label}</td><td dir="auto">{value}</td></tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
              {!!section.references.length && (
                <small className="studio-draft-references">{section.references.map((ref) => <span key={ref}><bdi>{ref}</bdi></span>)}</small>
              )}
            </details>
          );
        })}
      </div>
    </div>
  );
}

function PreviewImage({ jobId, file }: { jobId: string; file: StudioFile }) {
  const url = fileUrl(jobId, file.name);
  return (
    <a className="studio-preview-image" href={url} target="_blank" rel="noreferrer" aria-label={"نمایش " + file.label}>
      {/* Authenticated, user-specific images are served by the API. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={url} alt={file.label} loading="lazy" />
    </a>
  );
}

function PagePreview({ job, previews }: { job: StudioJob; previews: StudioFile[] }) {
  const [index, setIndex] = useState(0);
  const current = Math.min(index, previews.length - 1);
  const file = previews[current];
  const slides = job.kind === "slides";
  const unit = slides ? "اسلاید" : "صفحهٔ";
  const count = slides ? job.slide_count : previews.length;
  return (
    <div className="studio-preview" role="region" aria-label={slides ? "پیش‌نمایش اسلایدها" : "پیش‌نمایش صفحات گزارش"}>
      <div className={slides ? "studio-preview-slides" : "studio-preview-pages"}>
        <PreviewImage key={file.name} jobId={job.id} file={file} />
      </div>
      {(previews.length > 1 || count) && (
        <div className="studio-slide-controls">
          {previews.length > 1 && (
            <button type="button" className="icon-button" aria-label={slides ? "اسلاید قبلی" : "صفحهٔ قبلی"} disabled={current === 0}
              onClick={() => setIndex(current - 1)}>
              <ChevronRight size={18} aria-hidden="true" />
            </button>
          )}
          <span aria-live="polite">
            {count ? unit + " " + faNumber(current + 1) + " از " + faNumber(count) :
              "پیش‌نمایش " + faNumber(current + 1) + " از " + faNumber(previews.length)}
            {file.template && templateLabels[file.template] && " · " + templateLabels[file.template]}
          </span>
          {previews.length > 1 && (
            <button type="button" className="icon-button" aria-label={slides ? "اسلاید بعدی" : "صفحهٔ بعدی"} disabled={current === previews.length - 1}
              onClick={() => setIndex(current + 1)}>
              <ChevronLeft size={18} aria-hidden="true" />
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function GraphicPreview({ job, file }: { job: StudioJob; file: StudioFile }) {
  const [zoomed, setZoomed] = useState(false);
  const mindmap = job.kind === "mindmap";
  const label = mindmap ? "پیش‌نمایش نقشهٔ ذهنی" : "پیش‌نمایش اینفوگرافیک";
  return (
    <div className="studio-preview" role="region" aria-label={label}>
      <div className="studio-preview-toolbar">
        <h4>{label}</h4>
        <button type="button" className="button secondary compact" onClick={() => setZoomed((current) => !current)}>
          {zoomed ? <Minimize size={15} aria-hidden="true" /> : <Expand size={15} aria-hidden="true" />}
          {zoomed ? "اندازهٔ متناسب" : "بزرگ‌نمایی"}
        </button>
      </div>
      <div className="studio-graphic-canvas" data-layout={job.kind} data-zoomed={zoomed} tabIndex={0}>
        <PreviewImage jobId={job.id} file={file} />
      </div>
    </div>
  );
}

export function StudioCard({ initial, onRevise, revisionActive, selectedModel }: {
  initial: StudioJob;
  onRevise: (target: StudioRevisionTarget) => void;
  revisionActive: boolean;
  selectedModel?: { id: string; name: string };
}) {
  // The keyed card owns updates after this snapshot. Reapplying an old parent
  // snapshot would overwrite a retry or a newer polling result on rerender.
  const [job, setJob] = useState(initial);
  const [retrying, setRetrying] = useState(false);
  const [requestError, setRequestError] = useState("");
  const pending = job.status === "queued" || job.status === "processing";
  useEffect(() => {
    // Do not read the previous ready result while the retry is being registered.
    if (!pending || retrying) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const next = await api<StudioJob>("/studio/" + job.id, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setJob(next);
        setRequestError("");
        if (next.status !== "queued" && next.status !== "processing") return;
      } catch (error) {
        if (controller.signal.aborted) return;
        setRequestError(error instanceof Error ? error.message : "بررسی وضعیت خروجی ممکن نشد.");
      }
      timer = setTimeout(refresh, 1500);
    }
    timer = setTimeout(refresh, 650);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [job.id, pending, retrying]);

  const endpoint = "/studio/" + encodeURIComponent(job.id);
  const retryModel = !job.default_model_only && job.model_id && selectedModel?.id !== job.model_id
    ? selectedModel : undefined;
  const retryBody = retryModel ? { model_id: retryModel.id } : undefined;
  async function action(path: string, body?: object) {
    const previous = job;
    setRetrying(true);
    setRequestError("");
    if (path.startsWith("/retry")) {
      const started = new Date().toISOString();
      setJob({
        id: job.id, kind: job.kind, status: "queued", phase: "queued",
        progress: {
          started_at: started, heartbeat_at: started,
          updates: [{ id: "retry", text: "در حال ثبت درخواست ساخت مجدد خروجی.", state: "running" }],
        },
      });
    }
    try {
      setJob(await api<StudioJob>(endpoint + path, {
        method: "POST", ...(body && { body: JSON.stringify(body) }),
      }));
    } catch (error) {
      // A lost response can still mean the request was accepted.
      try {
        setJob(await api<StudioJob>(endpoint));
      } catch {
        setJob(previous);
      }
      throw error;
    } finally {
      setRetrying(false);
    }
  }
  function reportAction(path: string, body?: object) {
    void action(path, body).catch((error) =>
      setRequestError(error instanceof Error ? error.message : "درخواست انجام نشد."));
  }
  function revise() {
    const draft = job.draft;
    if (draft) onRevise({ title: draft.title, submit: (message) => action("/revise", { version: draft.version, message }) });
  }

  const format = studioFormats[job.kind];
  const Icon = format.icon;
  const previews = job.files?.filter((file) => file.preview) ?? [];
  const downloadable = job.files?.filter((file) => file.download) ?? [];
  const template = job.files?.find((file) => file.template)?.template;
  return (
    <>
    <section className="studio-card" data-kind={job.kind} aria-label={format.label}>
      <header className="studio-card-heading">
        <span className="studio-icon"><Icon size={22} aria-hidden="true" /></span>
        <div>
          <small>{format.label}</small>
          <h3 aria-live="polite">{job.title || phaseLabels[job.status === "error" ? "error" : job.phase]}</h3>
        </div>
        {pending && <Spinner />}
      </header>
      <div className="studio-card-status" aria-live="polite">
        {job.error && <p className="studio-card-error">{job.error}</p>}
        {requestError && <p className="studio-card-error">{requestError}</p>}
        {job.warning && <p>{job.warning}</p>}
      </div>
      {!!job.coverage_gaps?.length && (
        <details className="studio-sources" open>
          <summary>موضوعاتی که شواهد بیشتری نیاز دارند</summary>
          <ul>{job.coverage_gaps.map((topic) => <li key={topic} dir="auto">{topic}</li>)}</ul>
        </details>
      )}
      {pending && job.feedback?.length ? (
        <p className="studio-pending-feedback" dir="auto">{job.feedback.at(-1)}</p>
      ) : null}
      {pending && <StudioProgress key={job.id + job.phase} job={job} />}
      {job.draft && (job.status === "review" || job.status === "error") && (
        <>
          <p className="studio-review-note">
            {!!job.slide_count && <>{faNumber(job.slide_count)} اسلاید · </>}
            {job.status === "review" ? "پیش‌نویس را بررسی کنید. فایل پس از تأیید شما ساخته می‌شود." :
              "آخرین پیش‌نویس آماده در پایین آمده است."}
          </p>
          <DraftContent job={job} draft={job.draft} key={job.draft.version} />
          <div className="studio-review-actions">
            {job.status === "review" && (
              <button className="button primary small" type="button" disabled={retrying || revisionActive}
                onClick={() => reportAction("/approve", { version: job.draft!.version })}>
                <Check size={16} aria-hidden="true" /> تأیید و ساخت فایل
              </button>
            )}
            <button className="button small" type="button" disabled={retrying || revisionActive} onClick={revise}>
              <Pencil size={15} aria-hidden="true" /> درخواست اصلاح
            </button>
          </div>
        </>
      )}
      {job.status === "error" && job.phase === "error" && (
        <div className="studio-review-actions">
          <button className="button small" disabled={retrying || revisionActive}
            onClick={() => reportAction("/retry", job.can_restart ? undefined : retryBody)}>
            <RotateCcw size={15} aria-hidden="true" /> تلاش دوباره
          </button>
          {job.can_restart && (
            <button className="button small" disabled={retrying}
              onClick={() => reportAction("/retry?restart=true", retryBody)}>
              آماده‌سازی پیش‌نویس جدید
              {retryModel && <> با <bdi>{retryModel.name}</bdi></>}
            </button>
          )}
        </div>
      )}
      {job.status === "ready" && (
        <>
          {job.kind !== "slides" && template && templateLabels[template] && (
            <p className="studio-review-note">قالب {templateLabels[template]}</p>
          )}
          <div className="studio-downloads">
            {downloadable.map((file, i) => (
              <a className={"button small" + (i === 0 ? " primary" : "")} key={file.name} href={fileUrl(job.id, file.name)} download>
                <Download size={16} aria-hidden="true" /> {file.label}
              </a>
            ))}
          </div>
          {job.kind === "report" ? (
            <ReportPreview key={job.id} jobId={job.id}
              fallback={previews.length ? <PagePreview job={job} previews={previews} /> : undefined} />
          ) : previews.length > 0 && (job.kind === "slides" ? (
            <PagePreview key={job.id} job={job} previews={previews} />
          ) : <GraphicPreview key={job.id} job={job} file={previews[0]} />)}
          {!!job.sources?.length && (
            <details className="studio-sources">
              <summary>منابع استفاده‌شده</summary>
              <ul>{job.sources.map((source) => (
                <li key={source.label}>
                  <bdi>{source.label}</bdi> {source.title}
                  {source.page !== null && "، ص. " + faNumber(source.page)}
                </li>
              ))}</ul>
            </details>
          )}
        </>
      )}
    </section>
    {job.status === "ready" && (
      <div className="message-actions">
        <button type="button" className="icon-button" disabled={retrying}
          onClick={() => reportAction("/retry", retryBody)}
          aria-label={retryModel ? "ساخت مجدد خروجی با " + retryModel.name : "ساخت مجدد خروجی"}
          title={retryModel ? "ساخت مجدد با " + retryModel.name : "ساخت مجدد"}>
          <RotateCcw size={16} aria-hidden="true" />
        </button>
      </div>
    )}
    </>
  );
}
