"use client";
import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  BookOpen,
  Eye,
  EyeOff,
  FileText,
  LockKeyhole,
  MessageSquareText,
  Network,
  ShieldCheck,
  ShieldUser,
  UserRound,
} from "lucide-react";
import { useApp } from "@/components/context";
import { api, setCsrf, API, publicAsset } from "@/components/api";
import { Brand, Spinner, ErrorBox } from "@/components/ui";

const loginArtwork = publicAsset("/login-atlas-background.jpg");
const features = [
  { label: "منابع دانش", icon: BookOpen },
  { label: "پاسخ زنده", icon: MessageSquareText },
  { label: "گزارش مستند", icon: FileText },
];

export default function Login() {
  const app = useApp(),
    router = useRouter();
  const loginTitle = app.branding.name === "اطلس"
    ? "دستیار دانش سازمانی اطلس"
    : app.branding.name;
  const [email, setEmail] = useState(""),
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
        body: JSON.stringify({ email, password }),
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
            <span aria-hidden="true">
              <Brand small />
            </span>
            <span className="login-brand-name">
              {loginTitle}
            </span>
          </div>
          <div className="login-form-heading">
            <span className="login-heading-icon" aria-hidden="true">
              <ShieldUser size={20} />
            </span>
            <h1>ورود به سیستم</h1>
          </div>
          <ErrorBox message={error} />
          <form onSubmit={login} className="login-form">
            <div className="login-field">
              <label htmlFor="login-username">نام کاربری یا ایمیل</label>
              <div className="input-with-icon" dir="rtl">
                <UserRound size={18} aria-hidden="true" />
                <input
                  id="login-username"
                  type="text"
                  dir="ltr"
                  autoComplete="username"
                  disabled={app.loading || busy}
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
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
                {busy ? (
                  <Spinner />
                ) : (
                  <>
                    ورود
                    <ArrowLeft size={19} />
                  </>
                )}
              </button>
              {options.sso_enabled && (
                <>
                  <div className="or-divider">
                    <span>یا</span>
                  </div>
                  <a
                    className="button secondary sso-button"
                    href={API + "/api/auth/sso/login"}
                  >
                    <Network size={18} />
                    {options.sso_name || "ورود سازمانی"}
                  </a>
                </>
              )}
            </div>
          </form>
          <div className="login-help">
            <ShieldCheck size={17} />
            <span>رمزتان را فراموش کرده‌اید؟ با مدیر سامانه تماس بگیرید.</span>
          </div>
        </div>
      </section>
      <section
        className="login-visual"
        aria-label="معرفی سامانه"
      >
        <img src={loginArtwork} alt="" fetchPriority="high" />
        <div className="visual-copy">
          <h2>اطلس</h2>
          <p>دستیار دانش سازمانی</p>
          <ul className="login-feature-tags" aria-label="امکانات اطلس">
            {features.map(({ label, icon: Icon }) => (
              <li key={label}>
                <Icon size={19} aria-hidden="true" />
                <span>{label}</span>
              </li>
            ))}
          </ul>
        </div>
      </section>
    </div>
  );
}
