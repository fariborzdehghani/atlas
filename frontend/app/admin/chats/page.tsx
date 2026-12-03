"use client";

import { Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ChevronLeft, MessageSquare, Search, UserRound } from "lucide-react";
import { api, faDate, faNumber } from "@/components/api";
import { MessageView, type ChatMessage } from "@/components/chat";
import { ResearchHistory } from "@/components/research-history";
import { ErrorBox, PageHead, Skeleton } from "@/components/ui";
import styles from "./page.module.css";

const page = "/admin/chats/";
const directory = "/admin/chats/users";
type Owner = {
  id: string;
  name: string;
  username: string | null;
  email: string;
  chat_count: number;
};
type Summary = { id: string; title: string; updated_at: string };
type Thread = {
  owner: string;
  title: string;
  messages: (ChatMessage & { created_at: string })[];
};

function Read<T>({
  path,
  back,
  children,
}: {
  path: string;
  back?: string;
  children: (data: T) => ReactNode;
}) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const request = new AbortController();
    api<T>(path, { signal: request.signal })
      .then((result) => {
        if (!request.signal.aborted) setData(result);
      })
      .catch((err) => {
        if (!request.signal.aborted) setError(err.message);
      });
    return () => request.abort();
  }, [path]);
  if (data !== null) return children(data);
  return (
    <>
      <PageHead title="گفت‌وگوهای کاربران" back={back} />
      {error ? <ErrorBox message={error} /> : <Skeleton variant="list" />}
    </>
  );
}

type Row = {
  id: string;
  title: string;
  detail?: string;
  meta: string;
  href: string;
  search: string;
};
function BrowseList({ rows, users = false }: { rows: Row[]; users?: boolean }) {
  const [query, setQuery] = useState("");
  const filtered = rows.filter((row) =>
    row.search.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()),
  );
  const label = users
    ? "جست‌وجوی نام، نام کاربری یا ایمیل"
    : "جست‌وجو در عنوان گفت‌وگوها";
  const Icon = users ? UserRound : MessageSquare;
  return (
    <>
      <div className="list-toolbar">
        <label className="search-field">
          <Search size={17} aria-hidden="true" />
          <input
            type="search"
            aria-label={label}
            placeholder={label}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
        <span className="muted">
          {faNumber(filtered.length)} {users ? "کاربر" : "گفت‌وگو"}
        </span>
      </div>
      {filtered.length ? (
        <ul className={styles.list}>
          {filtered.map((row) => (
            <li key={row.id}>
              <Link href={row.href} className={styles.row}>
                <span className={styles.icon}>
                  <Icon size={18} aria-hidden="true" />
                </span>
                <span className={styles.label}>
                  <strong dir="auto">{row.title}</strong>
                  {row.detail && (
                    <small>
                      <bdi>{row.detail}</bdi>
                    </small>
                  )}
                </span>
                <span className={styles.meta}>{row.meta}</span>
                <ChevronLeft size={16} aria-hidden="true" />
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p className={styles.empty}>
          {rows.length
            ? "نتیجه‌ای برای این جست‌وجو پیدا نشد."
            : users
              ? "کاربری پیدا نشد."
              : "این کاربر هنوز گفت‌وگویی ندارد."}
        </p>
      )}
    </>
  );
}

function Transcript({ thread, back }: { thread: Thread; back: string }) {
  const [research, setResearch] = useState<ChatMessage | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  return (
    <>
      <PageHead title={thread.title} description={thread.owner} back={back} />
      {thread.messages.length ? (
        <div className={styles.transcript}>
          {thread.messages.map((message) => (
            <section key={message.id}>
              <header className={styles.byline}>
                <strong>
                  {message.role === "user" ? thread.owner : "دستیار"}
                </strong>
                <time dateTime={message.created_at}>
                  {new Date(message.created_at).toLocaleString("fa-IR", {
                    dateStyle: "medium",
                    timeStyle: "short",
                  })}
                </time>
              </header>
              <MessageView
                message={message}
                researchOpen={research?.id === message.id}
                onResearch={(button) => {
                  trigger.current = button;
                  setResearch(message);
                }}
              />
            </section>
          ))}
        </div>
      ) : (
        <p className={styles.empty}>این گفت‌وگو هنوز پیامی ندارد.</p>
      )}
      {research && (
        <ResearchHistory
          entries={research.attributes.research}
          busy={false}
          onClose={() => {
            setResearch(null);
            trigger.current?.focus();
          }}
        />
      )}
    </>
  );
}

function ChatBrowser() {
  const params = useSearchParams();
  const user = params.get("user");
  const chat = params.get("chat");
  if (!user)
    return (
      <Read<Owner[]> key="users" path={directory}>
        {(owners) => (
          <>
            <PageHead
              title="گفت‌وگوهای کاربران"
              description="برای مشاهدهٔ گفت‌وگوها، یک کاربر انتخاب کنید."
            />
            <BrowseList
              users
              rows={owners.map((owner) => ({
                id: owner.id,
                title: owner.name,
                detail: owner.username || owner.email,
                search: [owner.name, owner.username, owner.email].join(" "),
                meta: faNumber(owner.chat_count) + " گفت‌وگو",
                href: page + "?user=" + encodeURIComponent(owner.id),
              }))}
            />
          </>
        )}
      </Read>
    );

  const listUrl = page + "?user=" + encodeURIComponent(user);
  const endpoint =
    directory + "/" + encodeURIComponent(user) + "/conversations";
  if (!chat)
    return (
      <Read<{ owner: string; conversations: Summary[] }>
        key={endpoint}
        path={endpoint}
        back={page}
      >
        {({ owner, conversations }) => (
          <>
            <PageHead title={"گفت‌وگوهای " + owner} back={page} />
            <BrowseList
              rows={conversations.map((c) => ({
                id: c.id,
                title: c.title,
                search: c.title,
                meta: faDate(c.updated_at),
                href: listUrl + "&chat=" + encodeURIComponent(c.id),
              }))}
            />
          </>
        )}
      </Read>
    );
  const detail = endpoint + "/" + encodeURIComponent(chat);
  return (
    <Read<Thread> key={detail} path={detail} back={listUrl}>
      {(thread) => <Transcript thread={thread} back={listUrl} />}
    </Read>
  );
}

export default function AdminChatsPage() {
  return (
    <Suspense fallback={<Skeleton variant="list" />}>
      <ChatBrowser />
    </Suspense>
  );
}
