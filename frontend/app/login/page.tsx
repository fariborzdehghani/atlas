"use client";
import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import {
  ClipboardList,
  Eye,
  EyeOff,
  LibraryBig,
  LockKeyhole,
  MessagesSquare,
  Network,
  ShieldCheck,
  UserRound,
} from "lucide-react";
import { useApp } from "@/components/context";
import { api, setCsrf, API, publicAsset } from "@/components/api";
import { Brand, Spinner, ErrorBox } from "@/components/ui";

const loginArtwork = publicAsset("/atlas-sign-in-petrochemical.webp");

export default function Login() {
  const app = useApp(),
    router = useRouter();
  const [username, setUsername] = useState(""),
    [password, setPassword] = useState(""),
    [show, setShow] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [options, setOptions] = useState<any>({});
  useEffect(() => {
    api("/auth/options")
      .then(setOptions)
      .catch(() => {});
    if (window.location.search.includes("error="))
      setError("ورود سازمانی ناموفق بود. دوباره امتحان کنید.");
  }, []);
  useEffect(() => {
    if (app.user && !app.loading) router.replace("/");
  }, [app.user, app.loading, router]);
  async function login(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await api("/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      setCsrf(result.csrf);
      await app.refresh();
      router.replace("/");
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="login-page">
      <section className="login-form-side">
        <div className="login-form-wrap">
          <div className="login-brand">
            <Brand />
          </div>
          <h1 className="login-form-heading">ورود به {app.branding.name}</h1>
          <ErrorBox message={error} />
          <form onSubmit={login} className="login-form">
            <div className="login-field">
              <label htmlFor="login-username">نام کاربری</label>
              <div className="input-with-icon" dir="rtl">
                <UserRound size={18} aria-hidden="true" />
                <input
                  id="login-username"
                  type="text"
                  dir="ltr"
                  autoComplete="username"
                  autoCapitalize="none"
                  spellCheck={false}
                  disabled={app.loading || busy}
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                />
              </div>
            </div>
            <div className="login-field">
              <label htmlFor="login-password">رمز عبور</label>
              <div className="input-with-icon" dir="rtl">
                <LockKeyhole size={18} aria-hidden="true" />
                <input
                  id="login-password"
                  type={show ? "text" : "password"}
                  dir="ltr"
                  required
                  autoComplete="current-password"
                  disabled={app.loading || busy}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
                <button
                  type="button"
                  className="icon-button"
                  aria-label={show ? "پنهان کردن رمز عبور" : "نمایش رمز عبور"}
                  disabled={app.loading || busy}
                  onClick={() => setShow(!show)}
                >
                  {show ? <EyeOff size={18} /> : <Eye size={18} />}
                </button>
              </div>
            </div>
            <div className="login-actions">
              <button
                className="button primary login-submit"
                type="submit"
                disabled={busy || app.loading}
              >
                {busy ? <Spinner /> : "ورود"}
              </button>
              {options.sso_enabled && (
                <a
                  className="button secondary sso-button"
                  href={API + "/api/auth/sso/login"}
                >
                  <Network size={18} aria-hidden="true" />
                  {options.sso_name || "ورود سازمانی"}
                </a>
              )}
            </div>
          </form>
          <div className="login-help">
            <ShieldCheck size={17} />
            <span>رمزتان را فراموش کرده‌اید؟ با مدیر سامانه تماس بگیرید.</span>
          </div>
        </div>
      </section>
      <div className="login-visual">
        <img src={loginArtwork} alt="" fetchPriority="high" />
        <div className="login-visual-caption">
          <span className="login-visual-icons" aria-hidden="true">
            <LibraryBig />
            <MessagesSquare />
            <ClipboardList />
          </span>
          <div>
            <h2>دستیار هوش مصنوعی سازمان</h2>
            <p>دسترسی به دانش، تجربیات و گزارشات سازمانی</p>
          </div>
        </div>
      </div>
    </div>
  );
}
