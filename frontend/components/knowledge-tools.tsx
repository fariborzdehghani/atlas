"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import {
  FolderPlus,
  Save,
  RefreshCw,
  Trash2,
  Upload,
  FolderSync,
} from "lucide-react";
import { api, faDate, faNumber } from "./api";
import { useApp } from "./context";
import { PageHead, ErrorBox, Spinner, SelectField, Confirm } from "./ui";

export function KnowledgeFolderPage() {
  const router = useRouter(),
    app = useApp();
  const [kb, setKb] = useState(""),
    [parent, setParent] = useState(""),
    [original, setOriginal] = useState(""),
    [name, setName] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  useEffect(() => {
    const p = new URLSearchParams(location.search);
    setKb(p.get("kb") || "");
    setParent(p.get("parent") || "");
    const old = p.get("rename") || "";
    setOriginal(old);
    if (old) {
      setName(old.split("/").pop() || "");
      setParent(old.split("/").slice(0, -1).join("/"));
    }
  }, []);
  const back = "/knowledge/?kb=" + kb + "&folder=" + encodeURIComponent(parent);
  return (
    <div className="content-scroll">
      <div className="page">
        <PageHead
          title={original ? "تغییر نام پوشه" : "ساخت پوشه"}
          back={back}
          description={parent ? "در پوشه: " + parent : "در ریشه پایگاه دانش"}
        />
        <ErrorBox message={error} />
        <form
          className="panel form-panel narrow-panel"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            try {
              if (!name.trim() || /[\\/]/.test(name))
                throw new Error("نام پوشه نباید شامل / یا \\ باشد.");
              const path = [parent, name.trim()].filter(Boolean).join("/");
              await api(`/knowledge/${kb}/folders`, {
                method: original ? "PUT" : "POST",
                body: JSON.stringify(
                  original ? { path: original, destination: path } : { path },
                ),
              });
              app.notify("پوشه ذخیره شد.");
              router.push(back);
            } catch (e: any) {
              setError(e.message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <label>
            نام پوشه
            <input
              autoFocus
              required
              maxLength={200}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <button className="button primary" disabled={busy || !kb}>
            {busy ? <Spinner /> : <FolderPlus size={17} />}ذخیره پوشه
          </button>
        </form>
      </div>
    </div>
  );
}

export function KnowledgeSyncPage() {
  const app = useApp();
  const [kb, setKb] = useState(""),
    [target, setTarget] = useState(""),
    [folders, setFolders] = useState<string[]>([]),
    [info, setInfo] = useState<any>(null),
    [source, setSource] = useState(""),
    [minutes, setMinutes] = useState(5),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const load = (id: string) => {
    if (app.user?.role === "admin")
      api(`/knowledge/${id}/syncs`)
        .then(setInfo)
        .catch((e) => setError(e.message));
  };
  useEffect(() => {
    const p = new URLSearchParams(location.search),
      id = p.get("kb") || "";
    setKb(id);
    setTarget(p.get("folder") || "");
    if (id) {
      api(`/knowledge/${id}/folders`)
        .then(setFolders)
        .catch((e) => setError(e.message));
      load(id);
      const t = setInterval(() => load(id), 8000);
      return () => clearInterval(t);
    }
  }, [app.user?.role]);
  const back = "/knowledge/?kb=" + kb + "&folder=" + encodeURIComponent(target);
  return (
    <div className="content-scroll">
      <div className="page">
        <PageHead
          title="همگام‌سازی پوشه"
          back={back}
          description="فایل‌های جدید اضافه و فایل‌های تغییرکرده جایگزین می‌شوند. حذف فایل از مبدأ، سند را از پایگاه حذف نمی‌کند."
        />
        <ErrorBox message={error} />
        <section className="panel form-panel narrow-panel">
          <h2>
            <Upload size={20} />
            پوشه روی رایانه شما
          </h2>
          <p className="muted">
            پوشه را انتخاب کنید تا ساختار و فایل‌های آن همگام شوند. برای دریافت
            تغییرات بعدی، دوباره همین پوشه را انتخاب کنید. مرورگر پس از بسته شدن
            صفحه به فایل‌های رایانه دسترسی ندارد.
          </p>
          <Link
            className="button secondary"
            href={`/knowledge/upload/?kb=${kb}&folder=${encodeURIComponent(target)}&mode=sync`}
          >
            انتخاب پوشه و همگام‌سازی
          </Link>
        </section>
        {app.user?.role === "admin" && (
          <>
            <form
              className="panel form-panel narrow-panel"
              onSubmit={async (e) => {
                e.preventDefault();
                setBusy(true);
                try {
                  await api(`/knowledge/${kb}/syncs`, {
                    method: "POST",
                    body: JSON.stringify({
                      source_path: source,
                      folder_path: target,
                      interval_minutes: minutes,
                    }),
                  });
                  setSource("");
                  load(kb);
                  app.notify(
                    "اتصال ساخته شد؛ بررسی پوشه به‌صورت خودکار آغاز می‌شود.",
                  );
                } catch (e: any) {
                  setError(e.message);
                } finally {
                  setBusy(false);
                }
              }}
            >
              <h2>
                <FolderSync size={20} />
                پوشه روی سرور
              </h2>
              <p className="muted">
                برای همگام‌سازی، پوشه را داخل مسیر زیر قرار دهید یا یک اشتراک
                شبکه را در زیرپوشه‌ای از آن متصل کنید. سرویس سامانه باید مجوز
                خواندن آن را داشته باشد.
              </p>
              <p className="muted">
                بررسی هنگام شروع برنامه، فعالیت در برنامه یا درخواست «بررسی
                اکنون» انجام می‌شود؛ زمان‌بندی دائمی اجرا نمی‌شود.
              </p>
              <code dir="ltr">{info?.root || "…"}</code>
              <label>
                مسیر کامل پوشه مبدأ
                <input
                  required
                  dir="ltr"
                  value={source}
                  onChange={(e) => setSource(e.target.value)}
                  placeholder={info?.root + "/engineering"}
                />
              </label>
              <label>
                پوشه مقصد
                <SelectField
                  value={target}
                  onChange={setTarget}
                  label="پوشه مقصد همگام‌سازی"
                  placeholder="ریشه پایگاه"
                  options={folders.map((p) => ({ value: p, label: p }))}
                />
              </label>
              <label>
                فاصله بررسی (دقیقه)
                <input
                  required
                  type="number"
                  min={1}
                  max={1440}
                  value={minutes}
                  onChange={(e) => setMinutes(Number(e.target.value))}
                />
              </label>
              <button className="button primary" disabled={busy || !kb}>
                {busy ? <Spinner /> : <Save size={17} />}اتصال پوشه
              </button>
            </form>
            {info?.sources.map((s: any) => (
              <section key={s.id} className="panel form-panel">
                <div className="list-toolbar">
                  <div>
                    <h3 dir="ltr">{s.source_path}</h3>
                    <p className="muted">
                      مقصد: {s.folder_path || "ریشه پایگاه"} · هر{" "}
                      {faNumber(s.interval_minutes)} دقیقه · آخرین بررسی:{" "}
                      {s.last_run ? faDate(s.last_run) : "در انتظار"}
                    </p>
                  </div>
                  <div className="actions">
                    <button
                      className="button secondary"
                      onClick={async () => {
                        try {
                          await api(`/knowledge/${kb}/syncs/${s.id}`, {
                            method: "PATCH",
                            body: JSON.stringify({ enabled: !s.enabled }),
                          });
                          load(kb);
                        } catch (e: any) {
                          setError(e.message);
                        }
                      }}
                    >
                      {s.enabled ? "توقف خودکار" : "فعال‌سازی خودکار"}
                    </button>
                    <button
                      className="button secondary"
                      onClick={async () => {
                        try {
                          await api(`/knowledge/${kb}/syncs/${s.id}/run`, {
                            method: "POST",
                          });
                          app.notify("همگام‌سازی در صف قرار گرفت.");
                          load(kb);
                        } catch (e: any) {
                          setError(e.message);
                        }
                      }}
                    >
                      <RefreshCw size={16} />
                      بررسی اکنون
                    </button>
                    <Confirm
                      title="حذف اتصال پوشه؟"
                      description="اسناد موجود در پایگاه حفظ می‌شوند؛ بررسی خودکار این پوشه متوقف می‌شود."
                      onConfirm={async () => {
                        try {
                          await api(`/knowledge/${kb}/syncs/${s.id}`, {
                            method: "DELETE",
                          });
                          load(kb);
                        } catch (e: any) {
                          setError(e.message);
                        }
                      }}
                    >
                      <button className="button text-danger">
                        <Trash2 size={16} />
                        حذف اتصال
                      </button>
                    </Confirm>
                  </div>
                </div>
                {s.result && (
                  <p className="muted">
                    جدید: {faNumber(s.result.created || 0)} · به‌روز:{" "}
                    {faNumber(s.result.updated || 0)} · بدون تغییر:{" "}
                    {faNumber(s.result.unchanged || 0)}
                  </p>
                )}
                {s.result?.errors?.map((e: string, i: number) => (
                  <ErrorBox key={i} message={e} />
                ))}
              </section>
            ))}
          </>
        )}
      </div>
    </div>
  );
}
