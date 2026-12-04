"use client";
import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { Link2 } from "lucide-react";
import { useApp } from "@/components/context";
import { api } from "@/components/api";
import { PageHead, ErrorBox, Spinner } from "@/components/ui";
export default function Identity() {
  const app = useApp(),
    router = useRouter();
  const [id, setId] = useState(""),
    [name, setName] = useState(""),
    [issuer, setIssuer] = useState(""),
    [subject, setSubject] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  useEffect(() => {
    const id = new URLSearchParams(location.search).get("id") || "";
    setId(id);
    api("/admin/users")
      .then((rows) => {
        const u = rows.find((u: any) => u.id === id);
        if (u) {
          setName(u.name);
          setIssuer(u.identities?.[0]?.issuer || "");
          setSubject(u.identities?.[0]?.subject || "");
        }
      })
      .catch((e) => setError(e.message));
  }, []);
  return (
    <>
      <PageHead
        title={"اتصال هویت سازمانی" + (name ? " · " + name : "")}
        back={"/admin/users/edit/?id=" + id}
        description="شناسه‌های تأییدشده حساب را از مدیر سرویس هویت دریافت کنید. حساب با شناسه‌های سرویس هویت متصل می‌شود."
      />
      <ErrorBox message={error} />
      <form
        className="panel form-panel narrow-panel"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          try {
            await api("/admin/users/" + id, {
              method: "PATCH",
              body: JSON.stringify({
                oidc_issuer: issuer,
                oidc_subject: subject,
              }),
            });
            app.notify("هویت سازمانی به حساب متصل شد.");
            router.push("/admin/users/");
          } catch (e: any) {
            setError(e.message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <label>
          Issuer
          <input
            required
            type="url"
            dir="ltr"
            value={issuer}
            onChange={(e) => setIssuer(e.target.value)}
            placeholder="https://identity.example/"
          />
          <small>دقیقاً برابر claim مربوط به iss در سرویس هویت باشد.</small>
        </label>
        <label>
          Subject
          <input
            required
            dir="ltr"
            value={subject}
            maxLength={500}
            onChange={(e) => setSubject(e.target.value)}
          />
          <small>مقدار ثابت claim مربوط به sub برای این کاربر.</small>
        </label>
        <button className="button primary" disabled={busy}>
          {busy ? <Spinner /> : <Link2 size={17} />}اتصال هویت به حساب
        </button>
      </form>
    </>
  );
}
