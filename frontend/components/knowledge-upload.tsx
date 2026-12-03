"use client";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Upload, FolderUp, RefreshCw } from "lucide-react";
import { api, faNumber, uploadWithProgress } from "./api";
import { attachmentTypes } from "./attachments";
import { UploadProgress, TransferProgress } from "./knowledge-progress";
import { useApp } from "./context";
import { PageHead, ErrorBox, Spinner, SelectField } from "./ui";

const acceptedExtensions = attachmentTypes.split(",");
export function KnowledgeUpload() {
  const app = useApp(),
    router = useRouter();
  const [kbs, setKbs] = useState<any[]>([]),
    [kb, setKb] = useState(""),
    [folder, setFolder] = useState(""),
    [folders, setFolders] = useState<string[]>([]),
    [mode, setMode] = useState("files"),
    [files, setFiles] = useState<File[]>([]),
    [ignored, setIgnored] = useState(0),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [progress, setProgress] = useState(""),
    [failures, setFailures] = useState<string[]>([]);
  const [metadata, setMetadata] = useState({
    title: "",
    site: "",
    domain: "technical",
    category: "general",
    equipment: "",
    applicability: "unknown",
  });
  const completed = useRef(new Set<string>()),
    input = useRef<HTMLInputElement>(null),
    progressRegion = useRef<HTMLDivElement>(null);
  const [transfer, setTransfer] = useState<TransferProgress | null>(null);
  const key = (f: File) => f.webkitRelativePath || f.name;
  useEffect(() => {
    const p = new URLSearchParams(location.search);
    setFolder(p.get("folder") || "");
    setMode(p.get("mode") === "sync" ? "sync" : "files");
    api("/knowledge")
      .then((rows) => {
        const available = rows.filter((k: any) => !k.private);
        setKbs(available);
        setKb(p.get("kb") || available[0]?.id || "");
      })
      .catch((e) => setError(e.message));
  }, []);
  useEffect(() => {
    if (kb)
      api(`/knowledge/${kb}/folders`)
        .then(setFolders)
        .catch((e) => setError(e.message));
  }, [kb]);
  const back = `/knowledge/?kb=${kb}&folder=${encodeURIComponent(folder)}`;
  const set = (k: string, v: string) => setMetadata((s) => ({ ...s, [k]: v }));
  return (
    <div className="content-scroll">
      <div className="page">
        <PageHead
          title={
            mode === "sync" ? "همگام‌سازی پوشه رایانه" : "افزودن فایل و پوشه"
          }
          back={back}
          description="ساختار زیرپوشه‌ها حفظ می‌شود و هر فایل جداگانه در صف پردازش قرار می‌گیرد."
        />
        <ErrorBox message={error} />
        <div ref={progressRegion}>
          {transfer && <UploadProgress value={transfer} />}
        </div>
        <form
          className="panel form-panel narrow-panel"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!files.length || !kb || busy) return;
            setBusy(true);
            setError("");
            setFailures([]);
            const totalBytes = files.reduce((sum, f) => sum + f.size, 0);
            let sentBytes = files.reduce(
              (sum, f) => sum + (completed.current.has(key(f)) ? f.size : 0),
              0,
            );
            setTransfer({
              totalBytes,
              sentBytes,
              registered: completed.current.size,
              totalFiles: files.length,
              currentFile: "",
              phase: "uploading",
            });
            requestAnimationFrame(() => {
              const region = progressRegion.current;
              const scroller = region?.closest(".content-scroll");
              if (region && scroller)
                scroller.scrollTo({
                  top:
                    scroller.scrollTop +
                    region.getBoundingClientRect().top -
                    scroller.getBoundingClientRect().top -
                    20,
                });
            });
            const failed: string[] = [];
            let created = 0,
              updated = 0,
              unchanged = 0;
            for (let i = 0; i < files.length; i++) {
              const f = files[i],
                path = key(f);
              if (completed.current.has(path)) continue;
              const offset = sentBytes;
              setTransfer(
                (prev) =>
                  prev && { ...prev, currentFile: path, phase: "uploading" },
              );
              try {
                const parent =
                  mode !== "files"
                    ? f.webkitRelativePath.split("/").slice(0, -1).join("/")
                    : "";
                const body = new FormData();
                Object.entries(metadata).forEach(([k, v]) =>
                  body.append(k, k === "title" && files.length > 1 ? "" : v),
                );
                body.append("kb_id", kb);
                body.append(
                  "folder_path",
                  [folder, parent].filter(Boolean).join("/"),
                );
                body.append("sync", String(mode === "sync"));
                body.append("file", f);
                const r = await uploadWithProgress(
                  "/documents",
                  body,
                  (fraction) => {
                    setTransfer(
                      (prev) =>
                        prev && {
                          ...prev,
                          sentBytes: offset + Math.floor(f.size * fraction),
                          phase: fraction >= 1 ? "saving" : "uploading",
                        },
                    );
                  },
                );
                if (r.sync_status === "updated") updated++;
                else if (r.sync_status === "unchanged") unchanged++;
                else created++;
                completed.current.add(path);
                sentBytes += f.size;
                setTransfer(
                  (prev) =>
                    prev && {
                      ...prev,
                      sentBytes,
                      registered: completed.current.size,
                    },
                );
              } catch (e: any) {
                failed.push(`${path}: ${e.message}`);
              }
            }
            setBusy(false);
            setFailures(failed);
            setTransfer(
              (prev) =>
                prev && {
                  ...prev,
                  sentBytes,
                  currentFile: "",
                  phase: failed.length ? "partial" : "complete",
                },
            );
            setProgress(
              `جدید: ${faNumber(created)} · به‌روز: ${faNumber(updated)} · بدون تغییر: ${faNumber(unchanged)} · خطا: ${faNumber(failed.length)}`,
            );
            if (!failed.length) {
              app.notify("فایل‌ها ثبت شدند و برای پردازش آماده‌اند.");
              router.push(back);
            }
          }}
        >
          <label>
            پایگاه دانش
            <SelectField
              label="پایگاه دانش"
              disabled={busy}
              value={kb}
              onChange={(v) => {
                setKb(v);
                setFolder("");
                completed.current.clear();
                setTransfer(null);
              }}
              options={kbs.map((k) => ({ value: k.id, label: k.name }))}
            />
            {!kbs.length && (
              <Link className="text-link" href="/knowledge/new/">
                ابتدا یک پایگاه بسازید
              </Link>
            )}
          </label>
          <label>
            پوشه مقصد
            <SelectField
              label="پوشه مقصد"
              disabled={busy}
              placeholder="ریشه پایگاه"
              value={folder}
              onChange={(v) => {
                setFolder(v);
                completed.current.clear();
                setTransfer(null);
              }}
              options={folders.map((p) => ({ value: p, label: p }))}
            />
          </label>
          <fieldset disabled={busy}>
            <legend>روش افزودن</legend>
            <div className="upload-modes">
              {[
                ["files", "انتخاب فایل‌ها", Upload],
                ["folder", "بارگذاری پوشه", FolderUp],
                ["sync", "همگام‌سازی پوشه", RefreshCw],
              ].map(([value, label, Icon]: any) => (
                <button
                  type="button"
                  className={
                    "button " + (mode === value ? "primary" : "secondary")
                  }
                  key={value}
                  onClick={() => {
                    setMode(value);
                    setFiles([]);
                    completed.current.clear();
                    setTransfer(null);
                    setFailures([]);
                    setIgnored(0);
                  }}
                >
                  <Icon size={16} />
                  {label}
                </button>
              ))}
            </div>
            <label className="upload-zone">
              <FolderUp size={28} />
              <strong>
                {files.length
                  ? `${faNumber(files.length)} فایل انتخاب شده`
                  : mode === "files"
                    ? "انتخاب یک یا چند فایل"
                    : "انتخاب پوشه از رایانه"}
              </strong>
              <span>
                PDF، Word، Markdown، TXT، CSV و تصویر · حداکثر ۵۰ مگابایت برای هر
                فایل
              </span>
              <input
                key={mode}
                ref={input}
                type="file"
                multiple
                {...(mode !== "files"
                  ? { webkitdirectory: "", directory: "" }
                  : { accept: attachmentTypes })}
                onChange={(e) => {
                  const all = Array.from(e.target.files || []);
                  const supported = all.filter(({ name }) =>
                    acceptedExtensions.some((ext) => name.toLowerCase().endsWith(ext)),
                  );
                  setFiles(supported);
                  setIgnored(all.length - supported.length);
                  completed.current.clear();
                  setTransfer(null);
                  setFailures([]);
                  setProgress("");
                }}
              />
            </label>
            {ignored > 0 && (
              <p className="muted">
                {faNumber(ignored)} فایل با قالب پشتیبانی‌نشده کنار گذاشته شد.
              </p>
            )}
            {files.length > 0 && (
              <div className="upload-file-list">
                {files.slice(0, 100).map((f) => (
                  <div key={key(f)}>
                    <span dir="auto">{key(f)}</span>
                    <small>{faNumber(Math.ceil(f.size / 1024))} کیلوبایت</small>
                  </div>
                ))}
                {files.length > 100 && (
                  <p className="muted">
                    و {faNumber(files.length - 100)} فایل دیگر
                  </p>
                )}
              </div>
            )}
            {mode === "sync" && (
              <div className="info-box">
                با انتخاب دوباره همین پوشه و مقصد، محتوای فایل‌ها مقایسه می‌شود؛
                فایل جدید اضافه و فایل تغییرکرده جایگزین می‌شود. فایل‌های
                حذف‌شده از رایانه در پایگاه باقی می‌مانند. برای بررسی خودکار، از
                اتصال پوشه سرور استفاده کنید.
              </div>
            )}
            <details className="upload-metadata">
              <summary>مشخصات و محدوده اسناد</summary>
              <div className="form-panel">
                {files.length <= 1 && (
                  <label>
                    عنوان سند
                    <input
                      maxLength={500}
                      value={metadata.title}
                      onChange={(e) => set("title", e.target.value)}
                      placeholder="در صورت خالی بودن، نام فایل استفاده می‌شود"
                    />
                  </label>
                )}
                <div className="field-grid">
                  <label>
                    دامنه
                    <SelectField
                      label="دامنه سند"
                      value={metadata.domain}
                      onChange={(v) => set("domain", v)}
                      options={[
                        { value: "technical", label: "فنی" },
                        { value: "nontechnical", label: "سازمانی و اداری" },
                      ]}
                    />
                  </label>
                  <label>
                    دسته‌بندی
                    <SelectField
                      label="دسته سند"
                      value={metadata.category}
                      onChange={(v) => set("category", v)}
                      options={[
                        ["general", "عمومی"],
                        ["pumps", "پمپ‌ها"],
                        ["exchangers", "مبدل‌ها"],
                        ["compressors", "کمپرسورها"],
                        ["steam-turbines", "توربین بخار"],
                        ["towers", "برج‌ها"],
                        ["tanks", "مخازن"],
                        ["instrumentation", "ابزار دقیق"],
                        ["transmitters", "ترانسمیترها"],
                        ["control-valves", "شیرهای کنترلی"],
                        ["procurement", "خرید و تدارکات"],
                        ["hr", "منابع انسانی"],
                        ["finance", "مالی"],
                        ["housing", "مسکن سازمانی"],
                      ].map(([value, label]) => ({ value, label }))}
                    />
                  </label>
                </div>
                <div className="field-grid">
                  <label>
                    کاربرد سند
                    <SelectField
                      label="کاربرد سند"
                      value={metadata.applicability}
                      onChange={(v) => set("applicability", v)}
                      options={[
                        { value: "unknown", label: "هنوز مشخص نیست" },
                        { value: "site-specific", label: "ویژه یک سایت" },
                        { value: "company-wide", label: "معتبر در کل سازمان" },
                      ]}
                    />
                  </label>
                  <label>
                    سایت
                    <input
                      dir="ltr"
                      value={metadata.site}
                      required={metadata.applicability === "site-specific"}
                      onChange={(e) => set("site", e.target.value)}
                      placeholder="S1 / S2"
                    />
                  </label>
                </div>
                <label>
                  شناسه تجهیزات
                  <input
                    dir="ltr"
                    value={metadata.equipment}
                    onChange={(e) => set("equipment", e.target.value)}
                    placeholder="P-1001 A, P-1001 B"
                  />
                  <small>
                    مشخصات برای همه فایل‌های این بارگذاری اعمال می‌شود. در
                    همگام‌سازی، مشخصات اسناد موجود حفظ می‌شود.
                  </small>
                </label>
              </div>
            </details>
          </fieldset>
          <p className="muted">
            پوشه‌های خالی از طریق انتخاب پوشه مرورگر منتقل نمی‌شوند؛ آن‌ها را در
            پایگاه بسازید. PDF اسکن‌شده به خروجی OCR نیاز دارد.
          </p>
          <button
            className="button primary"
            disabled={busy || !files.length || !kb}
          >
            {busy ? <Spinner /> : <Upload size={17} />}{" "}
            {failures.length
              ? "تلاش دوباره برای فایل‌های ناموفق"
              : mode === "sync"
                ? "شروع همگام‌سازی"
                : "بارگذاری فایل‌ها"}
          </button>
          {progress && <p role="status">{progress}</p>}
          {failures.map((f, i) => (
            <ErrorBox key={i} message={f} />
          ))}
        </form>
      </div>
    </div>
  );
}
