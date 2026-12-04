"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { LockKeyhole } from "lucide-react";
import { useApp } from "@/components/context";
import { api } from "@/components/api";
import { PageHead, ErrorBox, Spinner } from "@/components/ui";
export default function Account() {
  const app = useApp(),
    router = useRouter();
  const [current, setCurrent] = useState(""),
    [password, setPassword] = useState(""),
    [confirm, setConfirm] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  return (
    <div className="content-scroll">
      <div className="page">
        <PageHead
          title="حساب کاربری"
          description="اطلاعات حساب و گذرواژه خود را مدیریت کنید."
        />
        <section className="panel profile-panel">
          <span className="avatar large">{app.user?.name[0]}</span>
          <div>
            <h2>{app.user?.name}</h2>
            <p dir="ltr">{app.user?.username}</p>
          </div>
        </section>
        <ErrorBox message={error} />
        <form
          className="panel form-panel narrow-panel"
          onSubmit={async (e) => {
            e.preventDefault();
            if (password !== confirm) {
              setError("تکرار گذرواژه همخوانی ندارد.");
              return;
            }
            setBusy(true);
            try {
              await api("/auth/password", {
                method: "POST",
                body: JSON.stringify({ current, password }),
              });
              await app.refresh();
              app.notify("گذرواژه تغییر کرد. دوباره وارد شوید.");
              router.replace("/login/");
            } catch (e: any) {
              setError(e.message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <h2>تغییر گذرواژه</h2>
          <label>
            گذرواژه فعلی
            <input
              required
              dir="ltr"
              type="password"
              autoComplete="current-password"
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
            />
          </label>
          <label>
            گذرواژه جدید
            <input
              required
              dir="ltr"
              type="password"
              minLength={12}
              maxLength={256}
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <small>حداقل ۱۲ نویسه</small>
          </label>
          <label>
            تکرار گذرواژه جدید
            <input
              required
              dir="ltr"
              type="password"
              autoComplete="new-password"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
            />
          </label>
          <button className="button primary" disabled={busy}>
            {busy ? <Spinner /> : <LockKeyhole size={17} />}تغییر گذرواژه
          </button>
        </form>
      </div>
    </div>
  );
}
