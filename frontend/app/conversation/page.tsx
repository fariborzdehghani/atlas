"use client";
import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { Trash2, Save } from "lucide-react";
import { api } from "@/components/api";
import { useApp } from "@/components/context";
import { PageHead, ErrorBox, Confirm, Spinner } from "@/components/ui";
export default function ConversationSettings() {
  const app = useApp(),
    router = useRouter();
  const [id, setId] = useState(""),
    [title, setTitle] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    const id = new URLSearchParams(location.search).get("id") || "";
    setId(id);
    api("/conversations/" + id)
      .then((c) => setTitle(c.title))
      .catch((e) => setError(e.message));
  }, []);
  return (
    <div className="content-scroll">
      <div className="page">
        <PageHead title="مدیریت گفت‌وگو" back={"/?c=" + id} />
        <ErrorBox message={error} />
        <form
          className="panel form-panel narrow-panel"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            try {
              await api("/conversations/" + id, {
                method: "PATCH",
                body: JSON.stringify({ title }),
              });
              await app.refreshConversations();
              router.push("/?c=" + id);
            } catch (e: any) {
              setError(e.message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <label>
            عنوان گفت‌وگو
            <input
              required
              maxLength={200}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </label>
          <button className="button primary" disabled={busy}>
            {busy ? <Spinner /> : <Save size={17} />}ذخیره عنوان
          </button>
        </form>
        <Confirm
          title="گفت‌وگو حذف شود؟"
          description="همه پیام‌های این گفت‌وگو حذف می‌شوند و قابل بازیابی نخواهند بود."
          onConfirm={async () => {
            try {
              await api("/conversations/" + id, { method: "DELETE" });
              await app.refreshConversations();
              router.push("/?new=1");
            } catch (e: any) {
              setError(e.message);
            }
          }}
        >
          <button className="button text-danger">
            <Trash2 size={16} />
            حذف گفت‌وگو
          </button>
        </Confirm>
      </div>
    </div>
  );
}
