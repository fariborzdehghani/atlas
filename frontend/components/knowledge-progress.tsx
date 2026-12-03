"use client";
import { CheckCircle2, AlertCircle, Upload } from "lucide-react";
import { faNumber } from "./api";
import { Spinner } from "./ui";

const bytes = (value: number) => {
  const unit =
    value >= 1024 ** 3 ? 1024 ** 3 : value >= 1024 ** 2 ? 1024 ** 2 : 1024;
  return (
    new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 }).format(
      value / unit,
    ) +
    (unit === 1024
      ? " کیلوبایت"
      : unit === 1024 ** 2
        ? " مگابایت"
        : " گیگابایت")
  );
};
export type TransferProgress = {
  totalBytes: number;
  sentBytes: number;
  registered: number;
  totalFiles: number;
  currentFile: string;
  phase: "uploading" | "saving" | "complete" | "partial";
};
export function UploadProgress({ value }: { value: TransferProgress }) {
  const percent = value.totalBytes
    ? Math.floor((100 * value.sentBytes) / value.totalBytes)
    : 0;
  return (
    <section className="upload-progress panel" aria-label="وضعیت بارگذاری">
      <div className="progress-title">
        <span className="tinted-icon">
          <Upload size={20} />
        </span>
        <div>
          <h2>
            {value.phase === "complete"
              ? "انتقال فایل‌ها کامل شد"
              : value.phase === "partial"
                ? "بارگذاری نیازمند ادامه است"
                : "در حال بارگذاری پایگاه دانش"}
          </h2>
          <p>
            {faNumber(value.registered)} از {faNumber(value.totalFiles)} فایل
            ثبت شده
          </p>
        </div>
        <strong>{faNumber(percent)}٪</strong>
      </div>
      <progress
        aria-label="پیشرفت انتقال فایل‌ها"
        max={value.totalBytes || 1}
        value={value.sentBytes}
      />
      <div className="progress-details">
        <span>
          {bytes(value.sentBytes)} از {bytes(value.totalBytes)}
        </span>
        <span>
          {value.phase === "saving"
            ? "در حال ثبت فایل در سرور…"
            : value.phase === "complete"
              ? "فایل‌ها برای پردازش ثبت شدند"
              : value.phase === "partial"
                ? "فایل‌های ناموفق را دوباره ارسال کنید"
                : "در حال انتقال فایل…"}
        </span>
      </div>
      {value.currentFile && (
        <p className="upload-current-file" dir="auto">
          {value.currentFile}
        </p>
      )}
      {!["complete", "partial"].includes(value.phase) && (
        <p className="muted progress-note">
          تا پایان انتقال، این صفحه را باز نگه دارید. پردازش اسناد روی سرور
          ادامه پیدا می‌کند.
        </p>
      )}
    </section>
  );
}

export function KnowledgeProcessing({
  documents,
  compact = false,
  counts,
}: {
  documents?: { status: string }[];
  counts?: Record<string, number>;
  compact?: boolean;
}) {
  const total = counts
    ? Object.values(counts).reduce((a, b) => a + b, 0)
    : (documents || []).length;
  if (!total) return null;
  const count = (status: string) =>
    counts
      ? counts[status] || 0
      : (documents || []).filter((d) => d.status === status).length;
  const ready = count("ready");
  const failed = count("failed");
  const processing = count("processing");
  const queued = count("queued");
  if (compact && !queued && !processing && !failed) return null;
  const active = queued + processing > 0;
  return (
    <div
      className={
        "knowledge-processing " +
        (compact ? "compact-progress" : "panel") +
        (failed ? " has-failures" : "")
      }
    >
      <div className="processing-title">
        {active ? (
          <Spinner size={17} />
        ) : failed ? (
          <AlertCircle size={17} />
        ) : (
          <CheckCircle2 size={17} />
        )}
        <strong>
          {active
            ? "آماده‌سازی پایگاه دانش"
            : failed
              ? "برخی اسناد نیازمند بررسی‌اند"
              : "پایگاه دانش آماده است"}
        </strong>
        <span>
          {faNumber(ready)} از {faNumber(total)} سند آماده
        </span>
      </div>
      <progress
        aria-label="پیشرفت آماده‌سازی پایگاه دانش"
        max={total}
        value={ready}
      />
      {!compact && (
        <div className="progress-details">
          <span>
            {faNumber(processing)} در حال پردازش · {faNumber(queued)} در صف
          </span>
          {failed > 0 && (
            <span className="processing-errors">
              {faNumber(failed)} ناموفق؛ جزئیات را در فهرست اسناد بررسی کنید.
            </span>
          )}
        </div>
      )}
    </div>
  );
}
