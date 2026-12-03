"use client";

import { useEffect, useLayoutEffect, useRef, useState, type ComponentProps, type FormEvent, type ReactNode } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, ArrowUp, BookOpen, Check, ChevronDown, Download, FileText, Paperclip, Pencil, Plus, Shapes, X } from "lucide-react";
import { api, faNumber } from "./api";
import { attachmentDownloadUrl, attachmentTypes, getAttachment, uploadAttachment, type AttachmentFile, type UploadedAttachment } from "./attachments";
import { observeChatInsets } from "./chat-layout";
import { useApp } from "./context";
import { StudioCard, studioFormats, type StudioJob, type StudioKind, type StudioRevisionTarget } from "./studio";
import { ErrorBox, Spinner, ThemeToggle } from "./ui";
import styles from "./studio-workspace.module.css";

type StudioEntry = { id: string; kind: StudioKind; prompt: string };
type StudioSubmission = { prompt: string; attachments: AttachmentFile[]; unavailable_attachments: number };
type StudioJobDetail = StudioJob & { submission?: StudioSubmission | null };

const formatDescriptions: Record<StudioKind, string> = {
  slides: "اسلایدهای قابل ویرایش برای ارائه",
  report: "سند ساختاریافته برای مطالعه و اشتراک",
  infographic: "نمای تصویری از نکته‌ها و داده‌ها",
  mindmap: "نمای شاخه‌ای از مفاهیم و ارتباط‌ها",
};

const studioPath = "/studio/";
const jobPath = (id: string) => studioPath + "?job=" + encodeURIComponent(id);

function StudioBody({ children, history, composer }: { children: ReactNode; history: ReactNode; composer?: ReactNode }) {
  const scroller = useRef<HTMLDivElement>(null);
  const dock = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const scroll = scroller.current;
    const page = scroll?.parentElement;
    const footer = dock.current;
    if (page && scroll && footer) return observeChatInsets(page, scroll, footer);
  }, []);

  return (
    <>
      <div className={`chat-scroll ${styles.scroll}`} ref={scroller}>
        <div className={styles.layout}>
          {children}
          {history}
        </div>
      </div>
      <div className={`composer-area ${styles.footer}`} ref={dock} hidden={!composer}>
        {composer}
      </div>
    </>
  );
}

function StudioPrompt({ value, focusOnMount, ...props }: ComponentProps<"textarea"> & { focusOnMount?: boolean }) {
  const input = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const field = input.current;
    if (!field) return;
    field.style.height = "auto";
    field.style.height = Math.min(field.scrollHeight, 180) + "px";
  }, [value]);
  useEffect(() => {
    if (focusOnMount) input.current?.focus({ preventScroll: true });
  }, [focusOnMount]);

  return (
    <textarea {...props} ref={input} rows={1} value={value} dir="rtl" required
      onKeyDown={(event) => {
        if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
          event.preventDefault();
          event.currentTarget.form?.requestSubmit();
        }
      }} />
  );
}

function StudioForm({ history }: { history: ReactNode }) {
  const app = useApp();
  const router = useRouter();
  const [kind, setKind] = useState<StudioKind>("slides");
  const [prompt, setPrompt] = useState("");
  const [knowledge, setKnowledge] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [attachments, setAttachments] = useState<UploadedAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [statusCheckFailed, setStatusCheckFailed] = useState(false);
  const request = useRef<AbortController | null>(null);
  const uploadRequest = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const sourcesReady = !uploading && attachments.every(({ status }) => status === "ready");

  useEffect(() => () => {
    request.current?.abort();
    uploadRequest.current?.abort();
  }, []);

  useEffect(() => {
    const pending = attachments.filter(({ status }) => status !== "ready" && status !== "failed");
    if (!pending.length) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      const results = await Promise.allSettled(pending.map(({ id }) => getAttachment(id, controller.signal)));
      if (controller.signal.aborted) return;
      const updates = new Map<string, UploadedAttachment>();
      for (const result of results) {
        if (result.status === "fulfilled") updates.set(result.value.id, result.value);
      }
      setStatusCheckFailed(updates.size !== pending.length);
      setAttachments((current) => current.map((doc) => updates.get(doc.id) ?? doc));
    }, 1500);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [attachments]);

  async function attach(file: File) {
    if (uploadRequest.current || request.current || attachments.length >= 10) return;
    const controller = new AbortController();
    uploadRequest.current = controller;
    setUploading(true);
    setUploadError("");
    setStatusCheckFailed(false);
    try {
      const doc = await uploadAttachment(file, controller.signal);
      if (!controller.signal.aborted) setAttachments((current) => [...current, doc]);
    } catch (error) {
      if (!controller.signal.aborted) {
        setUploadError(error instanceof Error ? error.message : "پیوست فایل بارگذاری نشد.");
      }
    } finally {
      uploadRequest.current = null;
      if (!controller.signal.aborted) setUploading(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (request.current || !sourcesReady || !prompt.trim()) return;
    const controller = new AbortController();
    request.current = controller;
    setSubmitting(true);
    setError("");
    setUploadError("");
    try {
      const job = await api<StudioJob>("/studio", {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify({
          artifact: kind, message: prompt.trim(), knowledge, attachments: attachments.map(({ id }) => id),
        }),
      });
      if (controller.signal.aborted) return;
      void app.refreshConversations();
      router.push(jobPath(job.id));
    } catch (error) {
      if (controller.signal.aborted) return;
      setError(error instanceof Error ? error.message : "ساخت پیش‌نویس آغاز نشد.");
      request.current = null;
      setSubmitting(false);
    }
  }

  const composer = (
    <>
      <ErrorBox message={uploadError || error} />
      <form className="composer" onSubmit={submit} aria-label="ساخت خروجی">
        {attachments.length > 0 && (
          <ul className={`attachment-list ${styles.attachmentList}`} aria-label="فایل‌های منبع">
            {attachments.map(({ id, filename, status, error }) => (
              <li className="attachment-chip" key={id}>
                <FileText size={16} aria-hidden="true" />
                <span title={filename}>
                  <bdi>{filename}</bdi>
                  <small role="status">
                    {status === "ready" ? "آماده" : status === "failed"
                      ? (error || "خطا در پردازش") : "در حال پردازش…"}
                  </small>
                </span>
                <button type="button" aria-label={`حذف پیوست ${filename}`} disabled={submitting}
                  onClick={() => setAttachments((current) => current.filter((doc) => doc.id !== id))}>
                  <X size={14} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        )}
        {statusCheckFailed && attachments.some(({ status }) => status !== "ready" && status !== "failed") && (
          <p className={styles.loading} role="status">در حال تلاش دوباره برای بررسی وضعیت پیوست‌ها…</p>
        )}
        <StudioPrompt aria-label="موضوع و جزئیات خروجی" maxLength={30000} value={prompt}
          readOnly={submitting} onChange={(event) => setPrompt(event.target.value)}
          placeholder="موضوع و جزئیات خروجی را بنویسید…" />
        <div className="composer-tools">
          <div>
            <input ref={fileInput} type="file" hidden accept={attachmentTypes}
              onChange={(event) => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = "";
                if (file) void attach(file);
              }} />
            <button className="icon-button" type="button" aria-label={uploading ? "در حال بارگذاری فایل…" : "پیوست فایل"} title="پیوست فایل"
              disabled={submitting || uploading || attachments.length >= 10} onClick={() => fileInput.current?.click()}>
              {uploading ? <Spinner /> : <Paperclip size={21} aria-hidden="true" />}
            </button>
            <button type="button" className={"knowledge-toggle" + (knowledge ? " selected" : "")}
              aria-label="استفاده از دانش سازمانی" aria-pressed={knowledge} disabled={submitting}
              onClick={() => setKnowledge(!knowledge)}>
              <BookOpen size={16} aria-hidden="true" />
              {knowledge ? "دانش سازمانی" : "دانش سازمانی خاموش"}
            </button>
          </div>
          <button type="submit" className="send-button" aria-label={submitting ? "در حال ثبت درخواست…" : "ساخت پیش‌نویس"} title="ساخت پیش‌نویس"
            disabled={submitting || !sourcesReady || !prompt.trim()}>
            {submitting ? <Spinner /> : <ArrowUp size={22} aria-hidden="true" />}
          </button>
        </div>
      </form>
    </>
  );

  return (
    <StudioBody history={history} composer={composer}>
      <section className={`panel ${styles.section}`} aria-labelledby="studio-format-title">
        <div className={styles.sectionHeader}><h2 id="studio-format-title">قالب خروجی</h2></div>
        <fieldset className={styles.formats} aria-labelledby="studio-format-title" disabled={submitting}>
          {(Object.keys(studioFormats) as StudioKind[]).map((value) => {
            const { icon: Icon, label, format } = studioFormats[value];
            return (
              <label className={styles.format} key={value}>
                <input type="radio" name="studio-format" checked={kind === value} onChange={() => setKind(value)}
                  aria-label={label} />
                <span className="studio-icon"><Icon size={22} aria-hidden="true" /></span>
                <span className={styles.formatCopy}>
                  <strong>{label}</strong>
                  <span>{formatDescriptions[value]}</span>
                  <small dir="ltr">{format}</small>
                </span>
                <span className={styles.check} aria-hidden="true"><Check size={13} /></span>
              </label>
            );
          })}
        </fieldset>
      </section>
    </StudioBody>
  );
}

function SubmissionDetails({ submission }: { submission: StudioSubmission }) {
  const { prompt, attachments, unavailable_attachments: unavailable } = submission;
  return (
    <details className={styles.submission}>
      <summary>
        <span className={styles.submissionHeading}>
          <span>متن درخواست و پیوست ها</span>
          <span className={styles.submissionPreview} dir="rtl" aria-hidden="true">{prompt}</span>
        </span>
        <ChevronDown size={17} aria-hidden="true" />
      </summary>
      <div className={styles.submissionBody}>
        <p className={styles.submissionPrompt} dir="rtl">{prompt}</p>
        {attachments.length > 0 && (
          <ul aria-label="فایل‌های منبع">
            {attachments.map(({ id, filename }) => (
              <li key={id}>
                <a className="message-attachment" href={attachmentDownloadUrl(id)} aria-label={`دانلود ${filename}`}>
                  <Download size={14} aria-hidden="true" />
                  <bdi>{filename}</bdi>
                </a>
              </li>
            ))}
          </ul>
        )}
        {unavailable > 0 && <p className={styles.empty}>{faNumber(unavailable)} پیوست در دسترس نیست</p>}
      </div>
    </details>
  );
}

function StudioOutput({ id, history }: { id: string; history: ReactNode }) {
  const [job, setJob] = useState<StudioJobDetail | null>(null);
  const [loadingError, setLoadingError] = useState("");
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [revision, setRevision] = useState<StudioRevisionTarget | null>(null);
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const [revisionError, setRevisionError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    api<StudioJobDetail>("/studio/" + encodeURIComponent(id) + "?include_submission=true", { signal: controller.signal })
      .then((value) => { if (!controller.signal.aborted) setJob(value); })
      .catch((error: Error) => { if (!controller.signal.aborted) setLoadingError(error.message); });
    return () => controller.abort();
  }, [id, loadAttempt]);

  function clearRevision() {
    setRevision(null);
    setNote("");
    setRevisionError("");
  }

  async function submitRevision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!revision || !note.trim() || sending) return;
    setSending(true);
    setRevisionError("");
    try {
      await revision.submit(note.trim());
      clearRevision();
    } catch (error) {
      setRevisionError(error instanceof Error ? error.message : "درخواست اصلاح ارسال نشد.");
    } finally {
      setSending(false);
    }
  }

  const composer = revision && (
    <>
      <ErrorBox message={revisionError} />
      <form className="composer composer-editing" onSubmit={submitRevision} aria-label="اصلاح خروجی">
        <div className="editing-banner studio-revision-banner">
          <Pencil size={14} aria-hidden="true" />
          <span>درخواست اصلاح <bdi>«{revision.title}»</bdi></span>
          <button className={styles.cancel} type="button" disabled={sending} onClick={clearRevision}>انصراف</button>
        </div>
        <StudioPrompt focusOnMount aria-label="درخواست اصلاح پیش‌نویس" maxLength={4000}
          value={note} readOnly={sending} onChange={(event) => setNote(event.target.value)}
          placeholder="تغییرهای مورد نظر را بنویسید…" />
        <div className={`composer-tools ${styles.revisionActions}`}>
          <button type="submit" className="send-button" aria-label="ارسال اصلاح" title="ارسال اصلاح"
            disabled={sending || !note.trim()}>
            {sending ? <Spinner /> : <ArrowUp size={22} aria-hidden="true" />}
          </button>
        </div>
      </form>
    </>
  );

  return (
    <StudioBody history={history} composer={composer}>
      <section aria-labelledby="studio-output-title" className={`panel ${styles.section}`}>
        <div className={styles.sectionHeader}><h2 id="studio-output-title">بررسی خروجی</h2></div>
        <div className={styles.output}>
          {job ? (
            <>
              {job.submission && <SubmissionDetails submission={job.submission} />}
              <StudioCard initial={job} revisionActive={Boolean(revision)} onRevise={setRevision} />
            </>
          ) : loadingError ? (
            <>
              <ErrorBox message={loadingError} />
              <button className="button secondary compact" type="button" onClick={() => {
                setLoadingError("");
                setLoadAttempt((attempt) => attempt + 1);
              }}>تلاش دوباره</button>
            </>
          ) : <p className={styles.loading} role="status"><Spinner /> در حال بارگذاری خروجی…</p>}
        </div>
      </section>
    </StudioBody>
  );
}

export default function StudioWorkspace() {
  const selected = useSearchParams().get("job");
  const [history, setHistory] = useState<StudioEntry[] | null>(null);
  const [historyError, setHistoryError] = useState("");
  const [historyAttempt, setHistoryAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api<StudioEntry[]>("/studio", { signal: controller.signal })
      .then((entries) => {
        if (controller.signal.aborted) return;
        setHistory(entries);
        setHistoryError("");
      })
      .catch((error: Error) => { if (!controller.signal.aborted) setHistoryError(error.message); });
    return () => controller.abort();
  }, [selected, historyAttempt]);

  const historyPanel = (
    <section className={`panel ${styles.section}`} aria-labelledby="studio-history-title">
      <div className={styles.sectionHeader}>
        <h2 id="studio-history-title">خروجی‌های اخیر</h2>
        {selected && <Link href={studioPath} className="button secondary compact"><Plus size={16} aria-hidden="true" /> خروجی جدید</Link>}
      </div>
      <div className={styles.history}>
        {historyError ? (
          <>
            <ErrorBox message={historyError} />
            <button type="button" className="button secondary compact" onClick={() => {
              setHistoryError("");
              setHistoryAttempt((attempt) => attempt + 1);
            }}>بارگذاری دوباره</button>
          </>
        ) : !history ? <p className={styles.loading} role="status"><Spinner /> در حال بارگذاری…</p> :
          history.length === 0 ? <p className={styles.empty}>هنوز خروجی‌ای ثبت نشده است.</p> : (
            <ul>
              {history.map(({ id, kind, prompt }) => {
                const { icon: Icon, label } = studioFormats[kind];
                return (
                  <li key={id}>
                    <Link href={jobPath(id)} aria-current={selected === id ? "page" : undefined}>
                      <span className="studio-icon"><Icon size={18} aria-hidden="true" /></span>
                      <span className={styles.historyCopy}><strong dir="auto">{prompt}</strong><small>{label}</small></span>
                      <ArrowLeft size={15} aria-hidden="true" />
                    </Link>
                  </li>
                );
              })}
            </ul>
          )}
      </div>
    </section>
  );

  return (
    <div className={`chat-page ${styles.workspace}`}>
      <header className={`chat-topbar ${styles.topbar}`}>
        <h1><Shapes size={19} aria-hidden="true" /> استودیو</h1>
        <div className="chat-top-actions">
          <ThemeToggle />
        </div>
      </header>
      {selected ? <StudioOutput id={selected} history={historyPanel} key={selected} /> : <StudioForm history={historyPanel} />}
    </div>
  );
}
