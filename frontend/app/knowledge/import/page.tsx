"use client";
import { useState, useEffect } from "react";
import Link from "next/link";
import { FolderInput } from "lucide-react";
import { api, faNumber } from "@/components/api";
import { PageHead, SelectField, ErrorBox, Spinner } from "@/components/ui";

type BundleJob = {
  id: string;
  kb_id: string;
  status: "queued" | "running" | "complete" | "error";
  checked?: number;
  total?: number;
  count?: number;
  error?: string;
};
type Library = { id: string; name: string; private: boolean };

const importPath = "/admin/bundle/import";

export default function BundleImport() {
  const [kbs, setKbs] = useState<Library[]>([]),
    [selected, setSelected] = useState(""),
    [job, setJob] = useState<BundleJob | null>(null),
    [loading, setLoading] = useState(true),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const active = job?.status === "queued" || job?.status === "running";

  useEffect(() => {
    Promise.all([api<Library[]>("/knowledge"), api<BundleJob | null>(importPath)])
      .then(([libraries, current]) => {
        const targets = libraries.filter((library) => !library.private);
        setKbs(targets);
        setJob(current);
        if (current && targets.some((library) => library.id === current.kb_id)) setSelected(current.kb_id);
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!active) return;
    let closed = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const current = await api<BundleJob | null>(importPath);
        if (closed) return;
        setJob(current);
        setError("");
      } catch {
        if (closed) return;
        setError("دریافت وضعیت ورود بسته موقتاً ممکن نیست. بررسی دوباره انجام می‌شود.");
      }
      timer = setTimeout(poll, 2000);
    };
    timer = setTimeout(poll, 2000);
    return () => {
      closed = true;
      clearTimeout(timer);
    };
  }, [active]);

  return (
    <div className="content-scroll">
      <div className="page">
        <PageHead
          title="ورود بسته استخراج فعلی"
          back="/knowledge/"
          description="دانش و مالکیت اسناد از catalog.json خوانده می‌شود؛ شناسه و فایل‌های اصلی جدول‌ها و شکل‌ها حفظ می‌شوند."
        />
        <ErrorBox message={error || job?.error || ""} />
        {active && (
          <section className="panel knowledge-processing" aria-live="polite">
            <div className="processing-title">
              <Spinner size={17} />
              <strong>{job.status === "queued" ? "ورود بسته در صف است" : "در حال بررسی بسته استخراج"}</strong>
              {!!job.total && <span>{faNumber(job.checked ?? 0)} از {faNumber(job.total)} سند بررسی شد</span>}
            </div>
            <progress aria-label="پیشرفت ورود بسته" max={job.total} value={job.total ? job.checked : undefined} />
          </section>
        )}
        {job?.status === "complete" && (
          <div className="info-box" role="status">
            {faNumber(job.count ?? 0)} سند وارد شد. وضعیت پردازش اسناد را در {" "}
            <Link href={`/knowledge/?kb=${job.kb_id}`}>پایگاه دانش</Link> ببینید.
          </div>
        )}
        <form
          className="panel form-panel narrow-panel"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            setError("");
            try {
              const current = await api<BundleJob>(importPath, {
                method: "POST",
                body: JSON.stringify({ kb_id: selected }),
              });
              setJob(current);
            } catch (e: any) {
              const current = await api<BundleJob | null>(importPath).catch(() => null);
              if (current?.kb_id === selected && current.id !== job?.id) setJob(current);
              else setError(e.message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <label>
            پایگاه دانش مقصد
            <SelectField
              label="پایگاه مقصد"
              value={selected}
              onChange={setSelected}
              disabled={loading || active || busy}
              options={kbs.map((k) => ({ value: k.id, label: k.name }))}
            />
          </label>
          <div className="info-box">
            ابتدا پوشه خروجی استخراج را روی سرور قرار دهید و مسیر آن را در
            تنظیمات «اتصال مدل‌ها و مسیریابی» مشخص کنید. فایل‌های تکراری دوباره وارد
            نمی‌شوند.
          </div>
          <button className="button primary" disabled={!selected || loading || active || busy}>
            {busy ? <Spinner /> : <FolderInput size={18} />}ورود فهرست اسناد
          </button>
        </form>
      </div>
    </div>
  );
}
