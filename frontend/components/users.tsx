"use client";
import { useState, useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Plus, Users, Search, UserRound, Save, ArrowLeft } from "lucide-react";
import { useApp } from "./context";
import { api, faDate, faNumber } from "./api";
import {
  PageHead,
  ErrorBox,
  Skeleton,
  Empty,
  SelectField,
  Toggle,
  Spinner,
} from "./ui";
const roles = [
  { value: "user", label: "کاربر" },
  { value: "editor", label: "مدیر دانش" },
  { value: "admin", label: "مدیر سامانه" },
];
export function UsersPage() {
  const app = useApp();
  const [users, setUsers] = useState<any[]>([]),
    [groups, setGroups] = useState<any[]>([]),
    [loading, setLoading] = useState(true),
    [search, setSearch] = useState(""),
    [error, setError] = useState("");
  useEffect(() => {
    Promise.all([api("/admin/users"), api("/admin/groups")])
      .then(([u, g]) => {
        setUsers(u);
        setGroups(g);
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);
  return (
    <>
      <PageHead
        title="کاربران و گروه‌های کاری"
        description="حساب‌ها، نقش‌ها و دسترسی به دانش سازمان را مدیریت کنید."
        action={
          <Link href="/admin/users/edit/" className="button primary">
            <Plus size={18} />
            کاربر جدید
          </Link>
        }
      />
      <ErrorBox message={error} />
      <div className="list-toolbar">
        <label className="search-field">
          <Search size={17} />
          <input
            placeholder="جست‌وجوی نام یا ایمیل"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
        <span className="muted">{faNumber(users.length)} حساب کاربری</span>
      </div>
      {loading ? (
        <Skeleton variant="list" />
      ) : (
        <div className="panel table-panel">
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>کاربر</th>
                  <th>نقش</th>
                  <th>گروه‌ها</th>
                  <th>وضعیت</th>
                  <th>تاریخ عضویت</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {users
                  .filter((u) =>
                    (u.name + " " + u.email)
                      .toLowerCase()
                      .includes(search.toLowerCase()),
                  )
                  .map((u) => (
                    <tr key={u.id}>
                      <td>
                        <div className="user-cell">
                          <span className="avatar">{u.name[0]}</span>
                          <div>
                            <strong>{u.name}</strong>
                            <small dir="ltr">{u.email}</small>
                          </div>
                        </div>
                      </td>
                      <td>{roles.find((r) => r.value === u.role)?.label}</td>
                      <td>
                        {u.groups
                          .map(
                            (id: string) =>
                              groups.find((g) => g.id === id)?.name,
                          )
                          .filter(Boolean)
                          .join("، ") || "—"}
                      </td>
                      <td>
                        <span
                          className={
                            "status-pill " + (u.active ? "success" : "")
                          }
                        >
                          {u.active ? "فعال" : "غیرفعال"}
                        </span>
                      </td>
                      <td className="nowrap">{faDate(u.created_at)}</td>
                      <td>
                        <Link
                          href={"/admin/users/edit/?id=" + u.id}
                          className="button secondary compact"
                        >
                          ویرایش
                        </Link>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <section className="panel groups-panel">
        <div className="section-title">
          <div>
            <h2>گروه‌های کاری</h2>
            <p>
              گروه‌ها را به پایگاه‌های دانش اختصاص دهید تا دسترسی اعضا مشخص شود.
            </p>
          </div>
          <Link className="button secondary compact" href="/admin/groups/new/">
            <Plus size={16} />
            گروه جدید
          </Link>
        </div>
        {groups.length ? (
          <div className="group-grid">
            {groups.map((g) => (
              <div className="group-card" key={g.id}>
                <Users size={21} />
                <strong>{g.name}</strong>
                <span>
                  {faNumber(
                    users.filter((u) => u.groups.includes(g.id)).length,
                  )}{" "}
                  عضو
                </span>
                <p>{g.description}</p>
              </div>
            ))}
          </div>
        ) : (
          <p className="muted">هنوز گروهی ایجاد نشده است.</p>
        )}
      </section>
    </>
  );
}
export function UserEditor() {
  const app = useApp(),
    router = useRouter();
  const [id, setId] = useState(""),
    [user, setUser] = useState<any>({
      name: "",
      email: "",
      username: "",
      password: "",
      role: "user",
      groups: [],
      active: true,
    }),
    [groups, setGroups] = useState<any[]>([]),
    [busy, setBusy] = useState(false),
    [loading, setLoading] = useState(true),
    [error, setError] = useState("");
  useEffect(() => {
    const ident = new URLSearchParams(location.search).get("id");
    setId(ident || "");
    Promise.all([api("/admin/users"), api("/admin/groups")])
      .then(([users, groups]) => {
        setGroups(groups);
        if (ident) {
          const found = users.find((u: any) => u.id === ident);
          if (!found) throw new Error("کاربر پیدا نشد.");
          setUser({ ...found, password: "" });
        }
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const body = { ...user };
      if (!body.password) delete body.password;
      if (!body.username) delete body.username;
      await api("/admin/users" + (id ? "/" + id : ""), {
        method: id ? "PATCH" : "POST",
        body: JSON.stringify(body),
      });
      app.notify("حساب کاربری ذخیره شد.");
      router.push("/admin/users/");
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  if (loading) return <Skeleton />;
  return (
    <>
      <PageHead
        title={id ? "ویرایش حساب کاربری" : "افزودن کاربر"}
        back="/admin/users/"
        description="اطلاعات حساب و سطح دسترسی کاربر را مشخص کنید."
      />
      <ErrorBox message={error} />
      <form className="panel form-panel narrow-panel" onSubmit={save}>
        <label>
          نام و نام خانوادگی
          <input
            required
            value={user.name}
            maxLength={150}
            onChange={(e) => setUser({ ...user, name: e.target.value })}
          />
        </label>
        <label>
          نام کاربری
          <input
            dir="ltr"
            value={user.username || ""}
            maxLength={50}
            minLength={3}
            onChange={(e) => setUser({ ...user, username: e.target.value })}
            placeholder="اختیاری؛ حروف انگلیسی، عدد، نقطه یا خط تیره"
          />
        </label>
        <label>
          ایمیل
          <input
            type="email"
            dir="ltr"
            required
            value={user.email}
            disabled={!!id}
            onChange={(e) => setUser({ ...user, email: e.target.value })}
          />
        </label>
        <label>
          {id ? "گذرواژه جدید" : "گذرواژه اولیه"}
          <input
            type="password"
            dir="ltr"
            autoComplete="new-password"
            value={user.password}
            required={!id}
            minLength={12}
            maxLength={256}
            onChange={(e) => setUser({ ...user, password: e.target.value })}
          />
          <small>
            {id
              ? "برای حفظ گذرواژه قبلی خالی بگذارید. تغییر گذرواژه نشست‌های کاربر را می‌بندد."
              : "حداقل ۱۲ نویسه؛ کاربر می‌تواند پس از ورود آن را تغییر دهد."}
          </small>
        </label>
        <label>
          نقش
          <SelectField
            label="نقش کاربر"
            value={user.role}
            onChange={(v) => setUser({ ...user, role: v || "user" })}
            options={roles}
          />
          <small>
            مدیر دانش می‌تواند مستندات را مدیریت کند. تنظیمات سامانه مخصوص مدیر
            است.
          </small>
        </label>
        <fieldset>
          <legend>گروه‌های کاری</legend>
          {groups.length ? (
            groups.map((g) => (
              <label className="check-row" key={g.id}>
                <input
                  type="checkbox"
                  checked={user.groups.includes(g.id)}
                  onChange={(e) =>
                    setUser({
                      ...user,
                      groups: e.target.checked
                        ? [...user.groups, g.id]
                        : user.groups.filter((id: string) => id !== g.id),
                    })
                  }
                />
                <span>{g.name}</span>
              </label>
            ))
          ) : (
            <p className="muted">گروهی ایجاد نشده است.</p>
          )}
        </fieldset>
        {id && (
          <div className="setting-row">
            <strong>فعال بودن حساب</strong>
            <Toggle
              checked={user.active}
              onChange={(v) => setUser({ ...user, active: v })}
              label="وضعیت حساب"
            />
          </div>
        )}
        {id && (
          <Link className="text-link" href={"/admin/users/identity/?id=" + id}>
            اتصال حساب به هویت سازمانی (SSO)
          </Link>
        )}
        <div className="form-footer">
          <Link className="button secondary" href="/admin/users/">
            انصراف
          </Link>
          <button className="button primary" disabled={busy}>
            {busy ? <Spinner /> : <Save size={17} />}ذخیره کاربر
          </button>
        </div>
      </form>
    </>
  );
}
export function GroupCreate() {
  const app = useApp(),
    router = useRouter();
  const [name, setName] = useState(""),
    [description, setDescription] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  return (
    <>
      <PageHead
        title="ساخت گروه کاری"
        back="/admin/users/"
        description="اعضای گروه را از صفحه ویرایش حساب هر کاربر مشخص کنید."
      />
      <ErrorBox message={error} />
      <form
        className="panel form-panel narrow-panel"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          try {
            await api("/admin/groups", {
              method: "POST",
              body: JSON.stringify({ name, description }),
            });
            app.notify("گروه ایجاد شد.");
            router.push("/admin/users/");
          } catch (e: any) {
            setError(e.message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <label>
          نام گروه
          <input
            required
            maxLength={100}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="مثلاً مهندسی و تعمیرات"
          />
        </label>
        <label>
          توضیح
          <textarea
            rows={3}
            maxLength={1000}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </label>
        <button className="button primary" disabled={busy}>
          {busy ? <Spinner /> : <Plus size={17} />}ایجاد گروه
        </button>
      </form>
    </>
  );
}
