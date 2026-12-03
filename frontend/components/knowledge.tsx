"use client";
import { useState, useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  BookOpen,
  Plus,
  Upload,
  FileText,
  Search,
  ArrowUpLeft,
  FolderClosed,
  Download,
  RefreshCw,
  Trash2,
  ShieldCheck,
  Save,
  Table2,
  Image as ImageIcon,
} from "lucide-react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useApp } from "./context";
import { api, API, faDate, faNumber } from "./api";
import { KnowledgeProcessing } from "./knowledge-progress";
import {
  PageHead,
  Empty,
  Skeleton,
  ErrorBox,
  Spinner,
  SelectField,
  Confirm,
} from "./ui";
const status: any = {
  queued: "در صف پردازش",
  processing: "در حال پردازش",
  ready: "آماده",
  failed: "نیازمند بررسی",
};
export function KnowledgePage() {
  const app = useApp();
  const [kbs, setKbs] = useState<any[]>([]),
    [docs, setDocs] = useState<any[]>([]),
    [selected, setSelected] = useState(""),
    [search, setSearch] = useState(""),
    [loading, setLoading] = useState(true),
    [error, setError] = useState("");
  const [page, setPage] = useState(0);
  const [total, setTotal] = useState(0);
  const [docsLoading, setDocsLoading] = useState(false);
  const pageSize = 50;
  const [folder, setFolder] = useState(""),
    [folders, setFolders] = useState<string[]>([]);
  useEffect(() => {
    const p = new URLSearchParams(location.search);
    setSelected(p.get("kb") || "");
    setFolder(p.get("folder") || "");
  }, []);
  async function loadFolders() {
    if (selected) {
      try {
        setFolders(await api(`/knowledge/${selected}/folders`));
      } catch (e: any) {
        setError(e.message);
      }
    } else setFolders([]);
  }
  useEffect(() => {
    loadFolders();
    const timer = setInterval(loadFolders, 8000);
    return () => clearInterval(timer);
  }, [selected]);
  const choose = (kb: string, path = "") => {
    setSelected(kb);
    setFolder(path);
    setPage(0);
    setSearch("");
    setDocs([]);
    setTotal(0);
    history.replaceState(
      null,
      "",
      kb
        ? `/knowledge/?kb=${kb}&folder=${encodeURIComponent(path)}`
        : "/knowledge/",
    );
  };
  const canEdit = ["admin", "editor"].includes(app.user?.role || "");
  async function load() {
    try {
      setKbs(await api("/knowledge"));
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    load();
    const t = setInterval(load, 8000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    if (!selected) {
      setDocs([]);
      setTotal(0);
      setDocsLoading(false);
      return;
    }
    let active = true;
    setDocsLoading(true);
    async function loadDocuments() {
      try {
        const params = new URLSearchParams({
          offset: String(page * pageSize),
          limit: String(pageSize),
          search,
          folder,
        });
        const result = await api(`/knowledge/${selected}/documents?${params}`);
        if (!active) return;
        if (page > 0 && page * pageSize >= result.total) {
          setPage(Math.max(0, Math.ceil(result.total / pageSize) - 1));
          return;
        }
        setDocs(result.items);
        setTotal(result.total);
        setError("");
      } catch (e: any) {
        if (active) setError(e.message);
      } finally {
        if (active) setDocsLoading(false);
      }
    }
    const delay = setTimeout(loadDocuments, 250);
    const timer = setInterval(loadDocuments, 8000);
    return () => {
      active = false;
      clearTimeout(delay);
      clearInterval(timer);
    };
  }, [selected, folder, search, page]);
  const filtered = docs;
  return (
    <div className="content-scroll">
      <div className="page">
        <PageHead
          title="دانش سازمان، در یک نگاه"
          description="مستندات، دستورالعمل‌ها و منابع در دسترس خود را مرور کنید."
          action={
            canEdit && (
              <div className="actions">
                {app.user?.role === "admin" && (
                  <Link className="button secondary" href="/knowledge/import/">
                    ورود بسته استخراج
                  </Link>
                )}
                <Link className="button secondary" href="/knowledge/new/">
                  <Plus size={17} />
                  پایگاه جدید
                </Link>
                <Link
                  className="button primary"
                  href={`/knowledge/upload/?kb=${selected}&folder=${encodeURIComponent(folder)}`}
                >
                  <Upload size={17} />
                  افزودن سند
                </Link>
              </div>
            )
          }
        />
        <ErrorBox message={error} />
        {loading ? (
          <Skeleton variant="list" />
        ) : !kbs.length ? (
          <Empty
            title="هنوز پایگاه دانشی در دسترس نیست"
            description={
              canEdit
                ? "نخستین پایگاه را بسازید و مستندات سازمان را به آن اضافه کنید."
                : "پس از تعیین دسترسی توسط مدیر، پایگاه‌های دانش اینجا نمایش داده می‌شوند."
            }
            action={
              canEdit && (
                <Link className="button primary" href="/knowledge/new/">
                  ساخت پایگاه دانش
                </Link>
              )
            }
          />
        ) : (
          <>
            <div className="kb-grid">
              {kbs.map((kb) => (
                <button
                  className={
                    "kb-card " + (selected === kb.id ? "selected" : "")
                  }
                  key={kb.id}
                  onClick={() => choose(selected === kb.id ? "" : kb.id)}
                >
                  <span className="tinted-icon">
                    <BookOpen size={22} />
                  </span>
                  <div>
                    <h2>{kb.name}</h2>
                    <p>{kb.description || "مستندات و منابع سازمانی"}</p>
                  </div>
                  <footer>
                    <span>{faNumber(kb.count)} سند</span>
                    <span>
                      {kb.private
                        ? "پیوست‌های شخصی"
                        : kb.groups.length
                          ? "دسترسی گروهی"
                          : "اعضای سازمان"}
                      <ShieldCheck size={13} />
                    </span>
                  </footer>
                  <KnowledgeProcessing
                    compact
                    counts={kb.status_counts || {}}
                  />
                </button>
              ))}
            </div>
            {selected && (
              <section className="knowledge-explorer panel">
                <div className="list-toolbar">
                  <nav className="folder-breadcrumb" aria-label="مسیر پوشه">
                    <button onClick={() => choose(selected)}>
                      {kbs.find((k) => k.id === selected)?.name ||
                        "ریشه پایگاه"}
                    </button>
                    {folder
                      .split("/")
                      .filter(Boolean)
                      .map((p, i, parts) => (
                        <span key={i}>
                          {" "}
                          /{" "}
                          <button
                            onClick={() =>
                              choose(selected, parts.slice(0, i + 1).join("/"))
                            }
                          >
                            {p}
                          </button>
                        </span>
                      ))}
                  </nav>
                  {canEdit && (
                    <div className="actions">
                      <Link
                        className="button secondary compact"
                        href={`/knowledge/folder/?kb=${selected}&parent=${encodeURIComponent(folder)}`}
                      >
                        <Plus size={16} />
                        پوشه جدید
                      </Link>
                      <Link
                        className="button secondary compact"
                        href={`/knowledge/sync/?kb=${selected}&folder=${encodeURIComponent(folder)}`}
                      >
                        <RefreshCw size={16} />
                        همگام‌سازی
                      </Link>
                      {folder && (
                        <>
                          <Link
                            className="button text-button compact"
                            href={`/knowledge/folder/?kb=${selected}&rename=${encodeURIComponent(folder)}`}
                          >
                            تغییر نام
                          </Link>
                          <Confirm
                            title="حذف پوشه خالی؟"
                            description="فقط پوشه بدون سند حذف می‌شود. اسناد را ابتدا منتقل یا حذف کنید."
                            onConfirm={async () => {
                              try {
                                await api(
                                  `/knowledge/${selected}/folders?path=${encodeURIComponent(folder)}`,
                                  { method: "DELETE" },
                                );
                                choose(
                                  selected,
                                  folder.split("/").slice(0, -1).join("/"),
                                );
                                loadFolders();
                              } catch (e: any) {
                                setError(e.message);
                              }
                            }}
                          >
                            <button
                              className="icon-button"
                              aria-label="حذف پوشه"
                            >
                              <Trash2 size={16} />
                            </button>
                          </Confirm>
                        </>
                      )}
                    </div>
                  )}
                </div>
                <div className="folder-grid">
                  {folders
                    .filter(
                      (p) => p.split("/").slice(0, -1).join("/") === folder,
                    )
                    .map((p) => (
                      <button
                        className="folder-card"
                        key={p}
                        onClick={() => choose(selected, p)}
                      >
                        <FolderClosed size={25} />
                        <span>{p.split("/").pop()}</span>
                      </button>
                    ))}
                </div>
                {!folders.some(
                  (p) => p.split("/").slice(0, -1).join("/") === folder,
                ) && (
                  <p className="muted">زیرپوشه‌ای در این مسیر وجود ندارد.</p>
                )}
              </section>
            )}
            {selected && (
              <KnowledgeProcessing
                counts={kbs.find((k) => k.id === selected)?.status_counts || {}}
              />
            )}
            {selected ? (
              <>
                <div className="list-toolbar">
                  <label className="search-field">
                    <Search size={17} />
                    <input
                      value={search}
                      onChange={(e) => {
                        setSearch(e.target.value);
                        setPage(0);
                      }}
                      placeholder="جست‌وجوی سند یا تجهیز"
                    />
                  </label>
                  <span>
                    {faNumber(total)} سند
                    {selected && app.user?.role === "admin" && (
                      <Link
                        className="button text-button compact"
                        href={"/knowledge/edit/?id=" + selected}
                      >
                        تنظیمات پایگاه
                      </Link>
                    )}
                    {selected && (
                      <button
                        className="button text-button compact"
                        onClick={() => choose("")}
                      >
                        بازگشت به پایگاه‌ها
                      </button>
                    )}
                  </span>
                </div>
                {docsLoading ? (
                  <Skeleton variant="list" />
                ) : filtered.length ? (
                  <div className="panel table-panel">
                    <div className="table-scroll">
                      <table>
                        <thead>
                          <tr>
                            <th>عنوان سند</th>
                            <th>سایت و تجهیز</th>
                            <th>وضعیت</th>
                            <th>تاریخ افزودن</th>
                            <th />
                          </tr>
                        </thead>
                        <tbody>
                          {filtered.map((d) => (
                            <tr key={d.id}>
                              <td>
                                <Link
                                  className="document-title"
                                  href={"/knowledge/document/?id=" + d.id}
                                >
                                  <span className="document-icon">
                                    {d.kind === "table" ? (
                                      <Table2 size={19} />
                                    ) : d.kind === "figure" ? (
                                      <ImageIcon size={19} />
                                    ) : (
                                      <FileText size={19} />
                                    )}
                                  </span>
                                  <div>
                                    <strong>{d.title}</strong>
                                    <small>
                                      {kbs.find((k) => k.id === d.kb_id)?.name}
                                    </small>
                                  </div>
                                </Link>
                              </td>
                              <td>
                                <span dir="ltr">
                                  {[d.site, ...d.equipment]
                                    .filter(Boolean)
                                    .join(" · ") || "—"}
                                </span>
                              </td>
                              <td>
                                <span
                                  className={
                                    "status-pill " +
                                    (d.status === "ready"
                                      ? "success"
                                      : d.status === "failed"
                                        ? "error"
                                        : "pending")
                                  }
                                >
                                  {status[d.status]}
                                </span>
                              </td>
                              <td className="nowrap">{faDate(d.created_at)}</td>
                              <td>
                                <Link
                                  className="icon-button"
                                  aria-label={"مشاهده " + d.title}
                                  href={"/knowledge/document/?id=" + d.id}
                                >
                                  <ArrowUpLeft size={18} />
                                </Link>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                ) : (
                  <Empty
                    title="سندی پیدا نشد"
                    description={
                      search
                        ? "واژه دیگری را جست‌وجو کنید."
                        : "اسناد این پایگاه پس از بارگذاری در این بخش نمایش داده می‌شوند."
                    }
                  />
                )}
                {total > pageSize && (
                  <nav className="list-toolbar" aria-label="صفحه‌بندی اسناد">
                    <button
                      className="button secondary"
                      disabled={page === 0 || docsLoading}
                      onClick={() => setPage(page - 1)}
                    >
                      قبلی
                    </button>
                    <span>
                      صفحه {faNumber(page + 1)} از{" "}
                      {faNumber(Math.ceil(total / pageSize))}
                    </span>
                    <button
                      className="button secondary"
                      disabled={(page + 1) * pageSize >= total || docsLoading}
                      onClick={() => setPage(page + 1)}
                    >
                      بعدی
                    </button>
                  </nav>
                )}
              </>
            ) : (
              <Empty
                title="یک پایگاه دانش را انتخاب کنید"
                description="برای مشاهده و جست‌وجوی فایل‌ها، روی پایگاه دانش موردنظر کلیک کنید."
              />
            )}
          </>
        )}
      </div>
    </div>
  );
}
export function KnowledgeCreate() {
  const app = useApp(),
    router = useRouter();
  const [name, setName] = useState(""),
    [description, setDescription] = useState(""),
    [groups, setGroups] = useState<any[]>([]),
    [selected, setSelected] = useState<string[]>([]),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [id, setId] = useState("");
  useEffect(() => {
    if (app.user?.role === "admin") api("/admin/groups").then(setGroups);
    const ident = new URLSearchParams(location.search).get("id");
    if (ident) {
      setId(ident);
      api("/knowledge")
        .then((rows) => {
          const row = rows.find((r: any) => r.id === ident);
          if (!row) throw new Error("پایگاه پیدا نشد.");
          setName(row.name);
          setDescription(row.description);
          setSelected(row.groups);
        })
        .catch((e) => setError(e.message));
    }
  }, [app.user]);
  return (
    <div className="content-scroll">
      <div className="page">
        <PageHead
          title={id ? "تنظیمات پایگاه دانش" : "ساخت پایگاه دانش"}
          back="/knowledge/"
          description="مستندات مرتبط را در یک پایگاه گردآوری و دسترسی اعضا را مشخص کنید."
        />
        <ErrorBox message={error} />
        <form
          className="panel form-panel narrow-panel"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            try {
              await api("/knowledge" + (id ? "/" + id : ""), {
                method: id ? "PUT" : "POST",
                body: JSON.stringify({
                  name,
                  description,
                  groups: selected,
                }),
              });
              router.push(id ? "/knowledge/?kb=" + id : "/knowledge/");
              app.notify("پایگاه دانش ذخیره شد.");
            } catch (e: any) {
              setError(e.message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <label>
            نام پایگاه
            <input
              required
              maxLength={150}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="مثلاً مستندات فنی سایت اول"
            />
          </label>
          <label>
            معرفی کوتاه
            <textarea
              rows={3}
              maxLength={2000}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
          {groups.length > 0 && (
            <fieldset>
              <legend>گروه‌های مجاز</legend>
              <p className="muted">
                اگر گروهی انتخاب نشود، همه کاربران سازمان دسترسی دارند.
              </p>
              {groups.map((g) => (
                <label key={g.id} className="check-row">
                  <input
                    type="checkbox"
                    checked={selected.includes(g.id)}
                    onChange={(e) =>
                      setSelected(
                        e.target.checked
                          ? [...selected, g.id]
                          : selected.filter((x) => x !== g.id),
                      )
                    }
                  />
                  {g.name}
                </label>
              ))}
            </fieldset>
          )}
          <p className="muted">
            تنظیمات بخش‌بندی و بازیابی برای همه پایگاه‌های دانش یکسان است.
            {app.user?.role === "admin" && (
              <>
                {" "}
                <Link href="/admin/modules/">تنظیمات سراسری بازیابی</Link>
              </>
            )}
          </p>
          <button className="button primary" disabled={busy}>
            {busy ? <Spinner /> : <Plus size={17} />}
            {id ? "ذخیره تغییرات" : "ساخت پایگاه دانش"}
          </button>
        </form>
        {id && (
          <div className="actions settings-followup">
            <button
              className="button secondary"
              onClick={async () => {
                try {
                  const r = await api(`/knowledge/${id}/reindex`, {
                    method: "POST",
                  });
                  app.notify(
                    `${faNumber(r.count)} سند در صف پردازش دوباره قرار گرفت.`,
                  );
                } catch (e: any) {
                  setError(e.message);
                }
              }}
            >
              <RefreshCw size={16} />
              پردازش دوباره اسناد پایگاه
            </button>
            <Confirm
              title="حذف پایگاه دانش؟"
              description="برای حذف پایگاه، ابتدا اسناد داخل آن را حذف کنید."
              onConfirm={async () => {
                try {
                  await api("/knowledge/" + id, { method: "DELETE" });
                  app.notify("پایگاه حذف شد.");
                  router.push("/knowledge/");
                } catch (e: any) {
                  setError(e.message);
                }
              }}
            >
              <button className="button text-danger">
                <Trash2 size={16} />
                حذف پایگاه دانش
              </button>
            </Confirm>
          </div>
        )}
      </div>
    </div>
  );
}
export { KnowledgeUpload as DocumentUpload } from "./knowledge-upload";
export function DocumentPage() {
  const app = useApp(),
    router = useRouter();
  const [doc, setDoc] = useState<any>(null),
    [table, setTable] = useState<any>(null),
    [error, setError] = useState("");
  const [folders, setFolders] = useState<string[]>([]),
    [destination, setDestination] = useState("");
  const canEdit = ["admin", "editor"].includes(app.user?.role || "");
  const load = () => {
    const id = new URLSearchParams(location.search).get("id");
    if (id)
      api("/documents/" + id)
        .then((d) => {
          setDoc(d);
          setDestination(d.folder_path || "");
          api(`/knowledge/${d.kb_id}/folders`)
            .then(setFolders)
            .catch((e) => setError(e.message));
          if (d.kind === "table")
            api("/assets/" + id + "/table")
              .then(setTable)
              .catch(() => {});
        })
        .catch((e) => setError(e.message));
    else setError("سندی انتخاب نشده است.");
  };
  useEffect(() => {
    load();
  }, []);
  return (
    <div className="content-scroll">
      <div className="page">
        <ErrorBox message={error} />
        {doc ? (
          <>
            <PageHead
              title={doc.title}
              back="/knowledge/"
              description={[doc.site, ...doc.equipment]
                .filter(Boolean)
                .join(" · ")}
              action={
                !doc.catalog_only ? (
                  <a
                    className="button secondary"
                    href={API + "/api/documents/" + doc.id + "/file"}
                  >
                    <Download size={17} />
                    دریافت فایل اصلی
                  </a>
                ) : undefined
              }
            />
            <div className="document-meta">
              <span>{doc.folder_path || "ریشه پایگاه"}</span>
              <span
                className={
                  "status-pill " +
                  (doc.status === "ready" ? "success" : "pending")
                }
              >
                {status[doc.status]}
              </span>
              <span>
                {doc.catalog_only
                  ? "دانش نمایه‌شده"
                  : `${faNumber(doc.chunk_count)} بخش متنی`}
              </span>
              <span>{faDate(doc.created_at)}</span>
            </div>
            {doc.error && <ErrorBox message={doc.error} />}
            <section className="panel document-preview">
              {doc.kind === "figure" ? (
                <img
                  className="document-figure"
                  src={API + "/api/assets/" + doc.id + "/image"}
                  alt={doc.title}
                />
              ) : table ? (
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        {table.headers.map((h: string, i: number) => (
                          <th key={i} dir="auto">
                            {h}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {table.rows.map((row: string[], i: number) => (
                        <tr key={i}>
                          {row.map((cell, j) => (
                            <td key={j} dir="auto">
                              {cell}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="markdown" dir="auto">
                  <Markdown remarkPlugins={[remarkGfm]}>
                    {doc.catalog_only
                      ? "متن این منبع از پایگاه برداری بازیابی می‌شود و فایل محلی ندارد. برای استفاده از آن، پایگاه دانش را در گفت‌وگو انتخاب کنید."
                      : doc.content ||
                        "پس از پایان پردازش، متن سند اینجا نمایش داده می‌شود."}
                  </Markdown>
                </div>
              )}
            </section>
            {canEdit && (
              <>
                <form
                  className="panel form-panel document-move"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    try {
                      await api(`/knowledge/${doc.kb_id}/move`, {
                        method: "PUT",
                        body: JSON.stringify({
                          document_id: doc.id,
                          folder_path: destination,
                        }),
                      });
                      app.notify("سند منتقل شد.");
                      load();
                    } catch (e: any) {
                      setError(e.message);
                    }
                  }}
                >
                  <label>
                    انتقال به پوشه
                    <SelectField
                      label="انتقال به پوشه"
                      placeholder="ریشه پایگاه"
                      value={destination}
                      onChange={setDestination}
                      options={folders.map((p) => ({ value: p, label: p }))}
                    />
                  </label>
                  <button
                    className="button secondary"
                    disabled={destination === (doc.folder_path || "")}
                  >
                    <Save size={16} />
                    انتقال سند
                  </button>
                </form>
                <div className="actions">
                  <button
                    className="button secondary"
                    disabled={
                      doc.catalog_only ||
                      ["queued", "processing"].includes(doc.status)
                    }
                    onClick={async () => {
                      await api("/documents/" + doc.id + "/reindex", {
                        method: "POST",
                      });
                      app.notify("سند دوباره در صف پردازش قرار گرفت.");
                      load();
                    }}
                  >
                    <RefreshCw size={16} />
                    پردازش دوباره
                  </button>
                  <Confirm
                    title="حذف این سند؟"
                    description="سند و بخش‌های بازیابی‌شده آن از پایگاه دانش حذف می‌شوند."
                    onConfirm={async () => {
                      await api("/documents/" + doc.id, { method: "DELETE" });
                      router.push("/knowledge/");
                    }}
                  >
                    <button className="button text-danger">
                      <Trash2 size={16} />
                      حذف سند
                    </button>
                  </Confirm>
                </div>
              </>
            )}
          </>
        ) : (
          !error && <Skeleton />
        )}
      </div>
    </div>
  );
}
