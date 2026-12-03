"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import {
  LayoutDashboard,
  Users,
  PlugZap,
  Workflow,
  ArrowUpRight,
  Plus,
  Check,
  Save,
  Trash2,
  RefreshCw,
  ImagePlus,
} from "lucide-react";
import { useApp } from "./context";
import { api, API, BASE_PATH, faNumber, faDate } from "./api";
import {
  PageHead,
  SelectField,
  Toggle,
  Spinner,
  Empty,
  ErrorBox,
  Skeleton,
  Confirm,
  Brand,
} from "./ui";
import { RetrievalFields } from "./retrieval-fields";
export function AdminOverview() {
  const [data, setData] = useState<any>(null),
    [error, setError] = useState("");
  useEffect(() => {
    api("/admin/overview")
      .then(setData)
      .catch((e) => setError(e.message));
  }, []);
  if (!data) return error ? <ErrorBox message={error} /> : <Skeleton />;
  return (
    <>
      <PageHead
        title="همه‌چیز، زیر نظر شما"
        description="وضعیت فضای کاری و دسترسی‌های سازمان را در یک نگاه بررسی کنید."
      />
      <div className="stat-grid">
        {[
          ["کاربران", data.users],
          ["اسناد سازمانی", data.documents],
          ["گفت‌وگوها", data.conversations],
          ["در صف پردازش", data.queued],
        ].map(([label, value]) => (
          <div className="stat-card" key={label}>
            <span>{label}</span>
            <strong>{faNumber(value)}</strong>
          </div>
        ))}
      </div>
      {data.v5_registration?.enabled && (
        <section className="panel">
          <h2>راه‌اندازی خودکار دانش فنی</h2>
          {data.v5_registration.status === "error" ? (
            <ErrorBox message={data.v5_registration.error} />
          ) : data.v5_registration.status === "ready" ? (
            <Link
              href={`/knowledge/folder/?id=${data.v5_registration.library_id}`}
            >
              {data.v5_registration.library_name} آماده است
            </Link>
          ) : (
            <p>
              ثبت خودکار منابع در حال آماده‌سازی است. وضعیت پس از تازه‌سازی صفحه
              نمایش داده می‌شود.
            </p>
          )}
        </section>
      )}
      <div className="overview-grid">
        <section className="panel">
          <h2>فضای کاری را آماده کنید</h2>
          <p className="muted">
            برای شروع، سرویس مدل را متصل و دانش سازمان را اضافه کنید.
          </p>
          <div className="setup-links">
            {[
              [
                "/admin/connections/",
                "اتصال مدل‌های هوش مصنوعی",
                "سرویس خارجی یا مدل‌های سرور H100",
                PlugZap,
              ],
              [
                "/knowledge/",
                "افزودن مستندات سازمان",
                "ساخت پایگاه دانش و تعیین دسترسی‌ها",
                Workflow,
              ],
              [
                "/admin/users/",
                "مدیریت کاربران",
                "ایجاد حساب و گروه‌های کاری",
                Users,
              ],
            ].map(([href, title, desc, Icon]: any) => (
              <Link href={href} key={href}>
                <span className="tinted-icon">
                  <Icon size={20} />
                </span>
                <div>
                  <strong>{title}</strong>
                  <small>{desc}</small>
                </div>
                <ArrowUpRight size={18} />
              </Link>
            ))}
          </div>
        </section>
        <section className="panel">
          <h2>رویدادهای اخیر</h2>
          {data.audit.length ? (
            data.audit.map((a: any, i: number) => (
              <div className="audit-row" key={i}>
                <span>
                  {(
                    {
                      login: "ورود به سامانه",
                      "user.create": "ایجاد حساب کاربری",
                      "settings.update": "تغییر تنظیمات",
                      "document.upload": "افزودن سند",
                      "branding.update": "تغییر هویت برنامه",
                      "knowledge.create": "ساخت پایگاه دانش",
                    } as any
                  )[a.action] || "تغییر تنظیمات فضای کاری"}
                </span>
                <small>{faDate(a.created_at)}</small>
              </div>
            ))
          ) : (
            <p className="muted">رویدادهای مدیریتی در این بخش ثبت می‌شوند.</p>
          )}
          <div className="storage-note">
            فضای آزاد سرور: <b>{faNumber(data.disk_free_gb)} گیگابایت</b>
          </div>
        </section>
      </div>
    </>
  );
}
export function ModulesPage() {
  const app = useApp();
  const [cfg, setCfg] = useState<any>(null),
    [saving, setSaving] = useState(false),
    [error, setError] = useState("");
  useEffect(() => {
    api("/admin/settings")
      .then(setCfg)
      .catch((e) => setError(e.message));
  }, []);
  async function save(next = cfg) {
    setSaving(true);
    setError("");
    try {
      const data = await api("/admin/settings", {
        method: "PUT",
        body: JSON.stringify(next),
      });
      setCfg(data);
      await app.refreshModels();
      app.notify("تنظیمات ذخیره شد.");
    } catch (e: any) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  }
  if (!cfg)
    return (
      <>
        <ErrorBox message={error} />
        <Skeleton />
      </>
    );
  const modules = [
    {
      id: "router",
      name: "مسیریاب هوشمند",
      description:
        "تشخیص دامنه، سایت، تجهیز و ادامه گفت‌وگو؛ جست‌وجو در محدوده مرتبط.",
      icon: Workflow,
    },
    {
      id: "tables",
      name: "جدول‌ها و مقادیر دقیق",
      description: "نمایش جدول اصلی و خواندن مقدار سلول با حفظ واحد و منبع.",
      icon: LayoutDashboard,
    },
    {
      id: "figures",
      name: "نمایش شکل‌ها و نمودارها",
      description:
        "نمایش تصویر اصلی نمودار یا نقشه، همراه با عنوان و صفحه منبع.",
      icon: ImagePlus,
    },
  ];
  return (
    <>
      <PageHead
        title="مسیریابی و ابزارهای دانش"
        description="هر قابلیت را مستقل فعال یا غیرفعال کنید. تغییرها از درخواست بعدی اعمال می‌شوند."
      />
      <ErrorBox message={error} />
      <div className="module-grid">
        {modules.map((m) => (
          <section className="module-card" key={m.id}>
            <div className="module-card-top">
              <span className="tinted-icon">
                <m.icon size={23} />
              </span>
              <Toggle
                label={m.name}
                checked={cfg.modules[m.id]}
                disabled={saving}
                onChange={(v) => {
                  const next = {
                    ...cfg,
                    modules: { ...cfg.modules, [m.id]: v },
                  };
                  setCfg(next);
                  save(next);
                }}
              />
            </div>
            <span
              className={"status-pill " + (cfg.modules[m.id] ? "success" : "")}
            >
              {cfg.modules[m.id] ? "فعال" : "غیرفعال"}
            </span>
            <h2>{m.name}</h2>
            <p>{m.description}</p>
            <div className="module-version">
              نسخه نصب‌شده{" "}
              <b dir="ltr">
                {cfg.module_versions?.[m.id]?.split(" ")[0] || "1.0.0"}
              </b>
            </div>
          </section>
        ))}
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
      >
        <section className="panel form-panel">
          <h2>تنظیمات سراسری بازیابی و پاسخ</h2>
          <RetrievalFields
            value={cfg}
            onChange={(values) => setCfg({ ...cfg, ...values })}
          />
          <div className="field-grid">
            <label>
              مدل مسیریابی
              <SelectField
                label="مدل مسیریابی"
                value={cfg.routing_provider_id}
                onChange={(v) => setCfg({ ...cfg, routing_provider_id: v })}
                placeholder="استفاده از مدل گفت‌وگو"
                options={cfg.providers
                  .filter((p: any) => p.kind === "routing")
                  .map((p: any) => ({ value: p.id, label: p.name || p.model }))}
              />
            </label>
          </div>
          <label>
            راهنمای پاسخ‌گویی
            <textarea
              rows={6}
              value={cfg.system_prompt}
              onChange={(e) =>
                setCfg({ ...cfg, system_prompt: e.target.value })
              }
            />
          </label>
        </section>
        <section className="panel form-panel">
          <h2>بسته استخراج و پایگاه برداری</h2>
          <p className="muted">
            بسته خروجی ابزار استخراج شامل catalog.json، متن‌ها، شکل‌ها و رجیستری
            جدول‌ها است.
          </p>
          <label>
            مسیر بسته استخراج روی سرور
            <input
              dir="ltr"
              value={cfg.bundle_path}
              onChange={(e) => setCfg({ ...cfg, bundle_path: e.target.value })}
              placeholder="/opt/atlas/data/v5"
            />
          </label>
          <div className="field-grid">
            <label>
              نشانی Qdrant
              <input
                dir="ltr"
                type="url"
                value={cfg.qdrant_url}
                onChange={(e) => setCfg({ ...cfg, qdrant_url: e.target.value })}
                placeholder="http://127.0.0.1:6335"
              />
            </label>
            <label>
              کلید Qdrant
              <input
                dir="ltr"
                type="password"
                autoComplete="new-password"
                value={cfg.qdrant_api_key}
                onChange={(e) =>
                  setCfg({ ...cfg, qdrant_api_key: e.target.value })
                }
                placeholder={
                  cfg.has_qdrant_api_key
                    ? "کلید قبلی حفظ می‌شود"
                    : "در صورت نیاز"
                }
              />
            </label>
          </div>
        </section>
        <div className="form-footer">
          <span>کنترل دسترسی اسناد همیشه اعمال می‌شود.</span>
          <button className="button primary" disabled={saving}>
            {saving ? <Spinner /> : <Save size={17} />}ذخیره تنظیمات
          </button>
        </div>
      </form>
      <section className="module-update-note">
        <RefreshCw size={22} />
        <div>
          <strong>ماژول‌های مستقل و قابل به‌روزرسانی</strong>
          <p>
            مسیریاب، جدول و شکل فایل‌ها و آزمون‌های مستقل دارند. به‌روزرسانی کد
            از مخزن گیت انجام می‌شود و تنظیمات شما حفظ خواهد شد.
          </p>
        </div>
      </section>
    </>
  );
}
export function ConnectionsPage() {
  const [cfg, setCfg] = useState<any>(null),
    [testing, setTesting] = useState("");
  const app = useApp();
  useEffect(() => {
    api("/admin/settings")
      .then(setCfg)
      .catch((e) => app.notify(e.message, true));
  }, []);
  const kinds: any = {
    chat: "گفت‌وگو",
    routing: "مسیریابی",
    embedding: "بردارسازی",
    reranker: "بازمرتب‌سازی",
  };
  if (!cfg) return <Skeleton />;
  return (
    <>
      <PageHead
        title="اتصال مدل‌ها"
        description="مدل‌های ابری و مدل‌های داخلی سازمان را از یک محل مدیریت کنید."
        action={
          <Link href="/admin/connections/edit/" className="button primary">
            <Plus size={18} />
            اتصال جدید
          </Link>
        }
      />
      {cfg.providers.length ? (
        <div className="connections-list">
          {cfg.providers.map((p: any) => (
            <section className="connection-card" key={p.id}>
              <div className="connection-icon">
                <PlugZap size={23} />
              </div>
              <div className="connection-info">
                <div>
                  <h2>{p.name || p.model}</h2>
                  <span className="tag">{kinds[p.kind]}</span>
                  {!p.enabled && <span className="tag">غیرفعال</span>}
                  {cfg.default_chat_id === p.id && (
                    <span className="tag blue">پیش‌فرض</span>
                  )}
                </div>
                <p dir="ltr">{p.model}</p>
                <small dir="ltr">{p.base_url}</small>
              </div>
              <div className="actions">
                <button
                  className="button secondary compact"
                  disabled={testing === p.id}
                  onClick={async () => {
                    setTesting(p.id);
                    try {
                      const data = await api(
                        "/admin/providers/" + p.id + "/test",
                        { method: "POST" },
                      );
                      app.notify(data.message);
                    } catch (e: any) {
                      app.notify(e.message, true);
                    } finally {
                      setTesting("");
                    }
                  }}
                >
                  {testing === p.id ? <Spinner /> : <RefreshCw size={15} />}
                  آزمایش اتصال
                </button>
                <Link
                  href={"/admin/connections/edit/?id=" + p.id}
                  className="button secondary compact"
                >
                  ویرایش
                </Link>
              </div>
            </section>
          ))}
        </div>
      ) : (
        <Empty
          title="هنوز مدلی متصل نشده است"
          description="با افزودن یک سرویس سازگار، گفت‌وگو و قابلیت‌های هوشمند را فعال کنید."
          action={
            <Link className="button primary" href="/admin/connections/edit/">
              افزودن نخستین اتصال
            </Link>
          }
        />
      )}
      <div className="info-box">
        نشانی و مدل را می‌توانید برای هر محیط جدا تنظیم کنید. کلیدها در سرور
        نگهداری می‌شوند و برای کاربران نمایش داده نمی‌شوند.
      </div>
    </>
  );
}
const generationNumberFields = [
  {
    key: "temperature", label: "دمای تولید (Temperature)",
    min: 0, max: 2, step: "any",
  },
  {
    key: "top_p", label: "Top P",
    min: 0, max: 1, step: "any",
  },
  {
    key: "max_output_tokens", label: "سقف توکن پاسخ نهایی",
    min: 1, max: 32768, step: 1,
  },
];

function clearVisionReference(provider: any, id: string) {
  if (provider.generation?.vision_provider_id !== id) return provider;
  return {
    ...provider,
    generation: { ...provider.generation, vision_provider_id: "" },
  };
}

export function ConnectionEditor() {
  const app = useApp(),
    router = useRouter();
  const [cfg, setCfg] = useState<any>(null),
    [item, setItem] = useState<any>({
      id: "",
      name: "",
      base_url: "",
      model: "",
      api_key: "",
      kind: "chat",
      enabled: true,
    }),
    [defaultItem, setDefault] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  useEffect(() => {
    api("/admin/settings")
      .then((data) => {
        setCfg(data);
        const id = new URLSearchParams(location.search).get("id");
        const p = data.providers.find((p: any) => p.id === id);
        if (p) {
          setItem({ ...p, api_key: "" });
          setDefault(data.default_chat_id === id);
        } else setItem((prev: any) => ({ ...prev, id: crypto.randomUUID() }));
      })
      .catch((e) => setError(e.message));
  }, []);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const edited = { ...item };
      if (edited.generation) {
        edited.generation = { ...edited.generation };
        for (const { key } of generationNumberFields) {
          const value = edited.generation[key];
          edited.generation[key] = value == null || value === "" ? null : Number(value);
        }
      }
      const next = {
        ...cfg,
        providers: [
          ...cfg.providers
            .filter((p: any) => p.id !== item.id)
            .map((p: any) =>
              item.kind === "chat" ? p : clearVisionReference(p, item.id),
            ),
          edited,
        ],
      };
      if (defaultItem || (!cfg.default_chat_id && item.kind === "chat"))
        next.default_chat_id = item.id;
      const roleKeys: any = {
        embedding: "embedding_provider_id",
        routing: "routing_provider_id",
        reranker: "reranker_provider_id",
      };
      if (roleKeys[item.kind]) next[roleKeys[item.kind]] = item.id;
      await api("/admin/settings", {
        method: "PUT",
        body: JSON.stringify(next),
      });
      await app.refreshModels();
      router.push("/admin/connections/");
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  if (!cfg) return <Skeleton />;
  const generation = item.generation ?? {};
  const setGeneration = (key: string, value: string | boolean | null) =>
    setItem((previous: any) => ({
      ...previous,
      generation: { ...previous.generation, [key]: value },
    }));
  return (
    <>
      <PageHead
        back="/admin/connections/"
        title={
          cfg.providers.some((p: any) => p.id === item.id)
            ? "ویرایش اتصال مدل"
            : "اتصال یک مدل جدید"
        }
        description="از API سازگار با Chat Completions، Embeddings یا Rerank استفاده کنید."
      />
      <ErrorBox message={error} />
      <form onSubmit={save} className="panel form-panel narrow-panel">
        <label>
          نام نمایشی
          <input
            value={item.name}
            onChange={(e) => setItem({ ...item, name: e.target.value })}
            placeholder="مثلاً دستیار فنی سازمان"
            required
            maxLength={100}
          />
        </label>
        <label>
          کاربرد مدل
          <SelectField
            label="کاربرد مدل"
            value={item.kind}
            onChange={(v) => setItem({ ...item, kind: v || "chat" })}
            options={[
              { value: "chat", label: "گفت‌وگو" },
              { value: "routing", label: "مسیریابی" },
              { value: "embedding", label: "بردارسازی" },
              { value: "reranker", label: "بازمرتب‌سازی" },
            ]}
          />
        </label>
        <label>
          نشانی پایه API
          <input
            type="url"
            dir="ltr"
            required
            value={item.base_url}
            onChange={(e) => setItem({ ...item, base_url: e.target.value })}
            placeholder="https://provider.example/v1"
          />
          <small>
            نشانی پایه را وارد کنید؛ مانند آدرسی که به ‎/v1 ختم می‌شود.
          </small>
        </label>
        <label>
          شناسه مدل
          <input
            dir="ltr"
            required
            value={item.model}
            onChange={(e) => setItem({ ...item, model: e.target.value })}
            placeholder="model-name"
            maxLength={200}
          />
        </label>
        <label>
          کلید دسترسی
          <input
            dir="ltr"
            type="password"
            autoComplete="new-password"
            value={item.api_key}
            onChange={(e) => setItem({ ...item, api_key: e.target.value })}
            placeholder={
              item.has_key
                ? "برای حفظ کلید قبلی خالی بگذارید"
                : "در صورت نیاز سرویس وارد کنید"
            }
          />
        </label>
        <div className="setting-row">
          <strong>فعال بودن اتصال</strong>
          <Toggle
            label="فعال بودن اتصال"
            checked={item.enabled}
            onChange={(v) => setItem({ ...item, enabled: v })}
          />
        </div>
        {item.kind === "chat" && (
          <>
            <div className="setting-row">
              <strong>مدل پیش‌فرض گفت‌وگو</strong>
              <Toggle
                label="مدل پیش‌فرض"
                checked={defaultItem}
                onChange={setDefault}
              />
            </div>
            <label>
              روش اجرای ایجنت
              <SelectField
                label="روش اجرای ایجنت"
                value={item.agent_engine ?? "custom"}
                onChange={(agent_engine) => setItem({ ...item, agent_engine })}
                allowEmpty={false}
                options={[
                  { value: "custom", label: "جریان اختصاصی اطلس" },
                  { value: "native", label: "فراخوانی بومی ابزارها" },
                ]}
              />
              <small>فراخوانی بومی فقط برای مدل‌های سازگار با ابزارها قابل استفاده است.</small>
            </label>
            <h2>تنظیمات تولید پاسخ</h2>
            <div className="field-grid">
              {generationNumberFields.map(({ key, label, min, max, step }) => (
                <label key={key}>
                  {label}
                  <input
                    type="number"
                    dir="ltr"
                    min={min}
                    max={max}
                    step={step}
                    placeholder="پیش‌فرض سرویس"
                    value={generation[key] ?? ""}
                    onChange={(e) => setGeneration(key, e.target.value)}
                  />
                </label>
              ))}
              <label>
                حالت تفکر
                <SelectField
                  label="حالت تفکر"
                  placeholder="پیش‌فرض سرویس"
                  value={generation.enable_thinking == null ? "" : String(generation.enable_thinking)}
                  onChange={(v) => setGeneration("enable_thinking", v ? v === "true" : null)}
                  options={[
                    { value: "true", label: "روشن" },
                    { value: "false", label: "خاموش" },
                  ]}
                />
                <small>برای سرویس‌هایی که کنترل حالت تفکر Qwen را پشتیبانی می‌کنند.</small>
              </label>
            </div>
            <label>
              مدل خواندن تصاویر
              <SelectField
                label="مدل خواندن تصاویر"
                placeholder="همین اتصال"
                value={generation.vision_provider_id || ""}
                onChange={(v) => setGeneration("vision_provider_id", v)}
                options={cfg.providers
                  .filter((p: any) => p.kind === "chat" && p.id !== item.id)
                  .map((p: any) => ({ value: p.id, label: p.name || p.model }))}
              />
              <small>اگر این سرویس ورودی تصویر نمی‌پذیرد، یک اتصال سازگار با تصویر انتخاب کنید.</small>
            </label>
            <label>
              دستور نگارش پاسخ
              <textarea
                dir="auto"
                rows={4}
                maxLength={2000}
                value={generation.answer_instructions ?? ""}
                onChange={(e) => setGeneration("answer_instructions", e.target.value)}
                placeholder="مثلاً املا، نیم‌فاصله و نشانه‌گذاری پاسخ فارسی را بازبینی کن."
              />
            </label>
          </>
        )}
        <div className="form-footer">
          <Link href="/admin/connections/" className="button secondary">
            انصراف
          </Link>
          <button className="button primary" disabled={busy}>
            {busy ? <Spinner /> : <Save size={17} />}ذخیره اتصال
          </button>
        </div>
      </form>
      {cfg.providers.some((p: any) => p.id === item.id) && (
        <Confirm
          title="حذف اتصال مدل؟"
          description="این اتصال از فهرست مدل‌های برنامه حذف می‌شود."
          onConfirm={async () => {
            try {
              const next = {
                ...cfg,
                providers: cfg.providers
                  .filter((p: any) => p.id !== item.id)
                  .map((p: any) => clearVisionReference(p, item.id)),
              };
              for (const key of [
                "default_chat_id",
                "routing_provider_id",
                "embedding_provider_id",
                "reranker_provider_id",
              ])
                if (next[key] === item.id) next[key] = "";
              await api("/admin/settings", {
                method: "PUT",
                body: JSON.stringify(next),
              });
              await app.refreshModels();
              router.push("/admin/connections/");
            } catch (e: any) {
              setError(e.message);
            }
          }}
        >
          <button className="button text-danger">
            <Trash2 size={16} />
            حذف این اتصال
          </button>
        </Confirm>
      )}
    </>
  );
}
export function SSOPage() {
  const app = useApp();
  const [cfg, setCfg] = useState<any>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  useEffect(() => {
    api("/admin/settings")
      .then(setCfg)
      .catch((e) => setError(e.message));
  }, []);
  if (!cfg) return <Skeleton />;
  const set = (key: string, value: any) =>
    setCfg({ ...cfg, oidc: { ...cfg.oidc, [key]: value } });
  return (
    <>
      <PageHead
        title="ورود سازمانی و SSO"
        description="کاربران می‌توانند با حساب محلی یا هویت سازمانی وارد شوند؛ نقش‌ها و دسترسی‌ها در همین برنامه مدیریت می‌شوند."
      />
      <ErrorBox message={error} />
      <form
        className="panel form-panel narrow-panel"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          try {
            setCfg(
              await api("/admin/settings", {
                method: "PUT",
                body: JSON.stringify(cfg),
              }),
            );
            app.notify("تنظیمات ورود سازمانی ذخیره شد.");
          } catch (e: any) {
            setError(e.message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <div className="setting-row">
          <div>
            <strong>فعال‌سازی ورود سازمانی</strong>
            <p>سازگار با OpenID Connect؛ برای اتصال Entra ID یا AD FS.</p>
          </div>
          <Toggle
            checked={cfg.oidc.enabled}
            onChange={(v) => set("enabled", v)}
            label="ورود سازمانی"
          />
        </div>
        <label>
          عنوان دکمه ورود
          <input
            value={cfg.oidc.name}
            onChange={(e) => set("name", e.target.value)}
          />
        </label>
        <label>
          نشانی Discovery
          <input
            dir="ltr"
            type="url"
            value={cfg.oidc.discovery_url}
            onChange={(e) => set("discovery_url", e.target.value)}
            placeholder="https://identity.example/.well-known/openid-configuration"
            required={cfg.oidc.enabled}
          />
        </label>
        <label>
          Client ID
          <input
            dir="ltr"
            value={cfg.oidc.client_id}
            onChange={(e) => set("client_id", e.target.value)}
            required={cfg.oidc.enabled}
          />
        </label>
        <label>
          Client Secret
          <input
            dir="ltr"
            type="password"
            autoComplete="new-password"
            value={cfg.oidc.client_secret}
            onChange={(e) => set("client_secret", e.target.value)}
            placeholder={
              cfg.oidc.has_client_secret ? "کلید قبلی حفظ می‌شود" : ""
            }
          />
        </label>
        <label>
          نشانی بازگشت
          <code className="copy-field" dir="ltr">
            {typeof location !== "undefined" ? location.origin : ""}
            {BASE_PATH + "/api/auth/sso/callback"}
          </code>
          <small>این نشانی را در سرویس هویت سازمان ثبت کنید.</small>
        </label>
        <div className="setting-row">
          <div>
            <strong>ساخت حساب در نخستین ورود</strong>
            <p>تنها برای هویت جدید با ایمیل تأییدشده؛ با نقش کاربر عادی.</p>
          </div>
          <Toggle
            label="ساخت حساب خودکار"
            checked={cfg.oidc.allow_provisioning}
            onChange={(v) => set("allow_provisioning", v)}
          />
        </div>
        <button className="button primary" disabled={busy}>
          {busy ? <Spinner /> : <Save size={17} />}ذخیره تنظیمات
        </button>
      </form>
      <div className="info-box">
        برای Active Directory محلی، سرویس فدراسیون مانند AD FS لازم است. اتصال
        SAML و همگام‌سازی LDAP در این نسخه پیاده‌سازی نشده‌اند.
      </div>
    </>
  );
}
export function BrandingPage() {
  const app = useApp();
  const [name, setName] = useState(""),
    [tagline, setTagline] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  useEffect(() => {
    setName(app.branding.name);
    setTagline(app.branding.tagline);
  }, [app.branding]);
  return (
    <>
      <PageHead
        title="هویت و ظاهر برنامه"
        description="نام و نشان سازمان را بدون تغییر کد تنظیم کنید. تغییرها در صفحه ورود و فضای کاری دیده می‌شوند."
      />
      <ErrorBox message={error} />
      <div className="branding-grid">
        <form
          className="panel form-panel"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            try {
              await api("/admin/branding", {
                method: "PUT",
                body: JSON.stringify({ name, tagline }),
              });
              await app.refreshBranding();
              app.notify("هویت برنامه به‌روز شد.");
            } catch (e: any) {
              setError(e.message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <h2>نام و معرفی</h2>
          <label>
            نام برنامه
            <input
              required
              maxLength={80}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            توضیح کوتاه
            <input
              maxLength={150}
              value={tagline}
              onChange={(e) => setTagline(e.target.value)}
            />
          </label>
          <button className="button primary" disabled={busy}>
            {busy ? <Spinner /> : <Save size={17} />}ذخیره تغییرات
          </button>
        </form>
        <section className="panel logo-panel">
          <h2>نشان برنامه</h2>
          <div className="brand-preview">
            <Brand />
          </div>
          <label className="button secondary logo-upload">
            <ImagePlus size={18} />
            انتخاب تصویر نشان
            <input
              type="file"
              hidden
              accept="image/png,image/jpeg,image/webp"
              onChange={async (e) => {
                if (!e.target.files?.[0]) return;
                const form = new FormData();
                form.append("file", e.target.files[0]);
                setBusy(true);
                try {
                  await api("/admin/branding/logo", {
                    method: "POST",
                    body: form,
                  });
                  await app.refreshBranding();
                  app.notify("نشان جدید ذخیره شد.");
                } catch (e: any) {
                  setError(e.message);
                } finally {
                  setBusy(false);
                }
              }}
            />
          </label>
          <p className="muted">
            PNG، JPEG یا WebP، حداکثر ۵ مگابایت.
            <br />
            تصویر مربعی با زمینه شفاف مناسب‌تر است.
          </p>
          {app.branding.logo_url && (
            <button
              className="button text-danger"
              disabled={busy}
              onClick={async () => {
                await api("/admin/branding/logo", { method: "DELETE" });
                await app.refreshBranding();
              }}
            >
              بازگشت به نشان پیش‌فرض
            </button>
          )}
        </section>
      </div>
    </>
  );
}
