"use client";
import { useState, useEffect, useRef, ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import Link from "next/link";
import {
  PanelRightClose,
  PanelRightOpen,
  SquarePen,
  Search,
  BookOpen,
  Settings2,
  ChevronUp,
  LogOut,
  MessageSquare,
  MessagesSquare,
  Shapes,
  MoreHorizontal,
  UserRound,
  X,
  Trash2,
} from "lucide-react";
import * as Dropdown from "@radix-ui/react-dropdown-menu";
import { useApp } from "./context";
import { api } from "./api";
import { Brand, Skeleton, Confirm, Spinner } from "./ui";
import { AdminLayout } from "./settings-layout";

function ConversationRow({
  id,
  title,
  generating,
  disabled,
  onDelete,
  onFocusFallback,
}: {
  id: string;
  title: string;
  generating: boolean;
  disabled: boolean;
  onDelete: (id: string) => void;
  onFocusFallback: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [menuSide, setMenuSide] = useState<"left" | "bottom">("left");
  const options = useRef<HTMLButtonElement>(null);
  return (
    <div className="conversation-row">
      <Link
        href={"/?c=" + id}
        className="conversation-link"
        title={title}
        aria-busy={generating}
      >
        {generating ? (
          <Spinner size={15} />
        ) : (
          <MessageSquare size={15} aria-hidden="true" />
        )}
        <span>{title}</span>
      </Link>
      <Dropdown.Root
        dir="rtl"
        modal={false}
        onOpenChange={(open) => {
          if (open) {
            // Leave space for the menu, the sidebar edge, and viewport padding.
            setMenuSide(window.innerWidth >= 600 ? "left" : "bottom");
          }
        }}
      >
        <Dropdown.Trigger
          ref={options}
          type="button"
          className="conversation-options"
          aria-label={"گزینه‌های گفت‌وگو: " + title}
          disabled={disabled}
        >
          <MoreHorizontal size={17} aria-hidden="true" />
        </Dropdown.Trigger>
        <Dropdown.Portal>
          <Dropdown.Content
            className="dropdown-menu"
            side={menuSide}
            align={menuSide === "left" ? "center" : "end"}
            sideOffset={menuSide === "left" ? 44 : 4}
            collisionPadding={8}
            onCloseAutoFocus={(event) => {
              if (confirming) event.preventDefault();
            }}
          >
            <Dropdown.Item
              className="dropdown-item destructive"
              onSelect={() => setConfirming(true)}
            >
              <Trash2 size={16} aria-hidden="true" />
              حذف گفت‌وگو
            </Dropdown.Item>
          </Dropdown.Content>
        </Dropdown.Portal>
      </Dropdown.Root>
      <Confirm
        open={confirming}
        onOpenChange={setConfirming}
        title="حذف گفت‌وگو؟"
        description={`«${title}» و تمام پیام‌های آن حذف می‌شوند.`}
        onConfirm={() => onDelete(id)}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          const button = options.current;
          if (button && !button.disabled) button.focus();
          else onFocusFallback();
        }}
      />
    </div>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const app = useApp(),
    path = usePathname(),
    router = useRouter();
  const [collapsed, setCollapsed] = useState(false),
    [mobileOpen, setMobile] = useState(false),
    [search, setSearch] = useState(""),
    [deleting, setDeleting] = useState<string | null>(null);
  const isLogin = path.replace(/\/$/, "") === "/login";
  const isStudio = path.replace(/\/$/, "") === "/studio";
  const searchInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!app.loading && !app.user && !isLogin) router.replace("/login/");
  }, [app.loading, app.user, isLogin, router]);
  useEffect(() => setMobile(false), [path]);
  async function deleteChat(id: string) {
    setDeleting(id);
    try {
      await api("/conversations/" + encodeURIComponent(id), {
        method: "DELETE",
      });
      if (new URLSearchParams(window.location.search).get("c") === id) {
        router.replace("/?new=1");
        setMobile(false);
      }
      await app.refreshConversations();
      app.notify("گفت‌وگو حذف شد.");
    } catch (error: any) {
      app.notify(error.message || "حذف گفت‌وگو انجام نشد.", true);
    } finally {
      setDeleting(null);
    }
  }
  if (isLogin) return children;
  if (app.loading || !app.user)
    return (
      <div className="initial-load">
        <Brand />
        <Skeleton />
      </div>
    );
  const isAdmin = app.user.role === "admin";
  const isAdminChats = path.replace(/\/$/, "") === "/admin/chats";
  return (
    <div
      className={
        "app-shell " +
        (collapsed ? "sidebar-collapsed" : "") +
        (mobileOpen ? " mobile-open" : "")
      }
    >
      {mobileOpen && (
        <button
          className="mobile-scrim"
          aria-label="بستن منو"
          onClick={() => setMobile(false)}
        />
      )}
      <aside className="sidebar">
        <div className="sidebar-top">
          <Link href="/" aria-label="صفحه اصلی">
            <Brand />
          </Link>
          <button
            className="icon-button collapse-control"
            aria-label="جمع کردن منو"
            onClick={() => setCollapsed(true)}
          >
            <PanelRightClose size={20} />
          </button>
          <button
            className="icon-button mobile-close"
            aria-label="بستن منو"
            onClick={() => setMobile(false)}
          >
            <X size={20} />
          </button>
        </div>
        <nav className="main-nav" aria-label="منوی اصلی">
          <Link href="/?new=1" className="new-chat">
            <SquarePen size={18} />
            گفت‌وگوی جدید
          </Link>
          {app.studioEnabled && (
            <Link href="/studio/" className={isStudio ? "active" : undefined}
              aria-current={isStudio ? "page" : undefined} onClick={() => setMobile(false)}>
              <Shapes size={18} aria-hidden="true" />
              استودیو
            </Link>
          )}
          {app.user.role === "editor" && (
            <Link
              href="/knowledge/"
              className={path.startsWith("/knowledge") ? "active" : ""}
            >
              <BookOpen size={18} />
              پایگاه‌های دانش
            </Link>
          )}
          {isAdmin && (
            <Link href="/admin/chats/" className={isAdminChats ? "active" : undefined}
              aria-current={isAdminChats ? "page" : undefined} onClick={() => setMobile(false)}>
              <MessagesSquare size={18} aria-hidden="true" />
              گفت‌وگوهای کاربران
            </Link>
          )}
          {isAdmin && (
            <Link
              href="/admin/"
              className={
                (!isAdminChats && path.startsWith("/admin")) || path.startsWith("/knowledge")
                  ? "active"
                  : ""
              }
            >
              <Settings2 size={18} />
              تنظیمات
            </Link>
          )}
        </nav>
        <div className="history-heading">
          گفت‌وگوهای شما{" "}
          <span>{app.conversations.length.toLocaleString("fa-IR")}</span>
        </div>
        <div
          className="sidebar-search"
          role="search"
          aria-label="جست‌وجوی گفت‌وگوها"
        >
          <Search size={18} aria-hidden="true" />
          <input
            ref={searchInput}
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="جست‌وجوی گفت‌وگوها"
            aria-label="جست‌وجوی گفت‌وگوها"
          />
          {search && (
            <button
              type="button"
              className="sidebar-search-clear"
              aria-label="پاک کردن جست‌وجو"
              onClick={() => {
                setSearch("");
                searchInput.current?.focus();
              }}
            >
              <X size={14} />
            </button>
          )}
        </div>
        <div className="conversation-list">
          {app.conversations
            .filter((c) => c.title.includes(search))
            .map((c) => (
              <ConversationRow
                key={c.id}
                id={c.id}
                title={c.title}
                generating={app.activeReply?.conversationId === c.id}
                disabled={deleting !== null}
                onDelete={deleteChat}
                onFocusFallback={() => searchInput.current?.focus()}
              />
            ))}
          {!app.conversations.length && (
            <p className="history-empty">گفت‌وگوهای شما اینجا ذخیره می‌شوند.</p>
          )}
          {app.conversations.length > 0 &&
            !app.conversations.some((c) => c.title.includes(search)) && (
              <p className="history-empty">گفت‌وگویی پیدا نشد.</p>
            )}
        </div>
        <div className="sidebar-footer">
          <Dropdown.Root dir="rtl">
            <Dropdown.Trigger className="account-trigger">
              <span className="avatar">{app.user.name.slice(0, 1)}</span>
              <span>
                <strong>{app.user.name}</strong>
                <small>
                  {isAdmin
                    ? "مدیر سامانه"
                    : app.user.role === "editor"
                      ? "مدیر دانش"
                      : "حساب سازمانی"}
                </small>
              </span>
              <ChevronUp
                className="account-chevron"
                size={17}
                aria-hidden="true"
              />
            </Dropdown.Trigger>
            <Dropdown.Portal>
              <Dropdown.Content
                className="dropdown-menu"
                side="top"
                align="start"
                sideOffset={8}
              >
                <Dropdown.Item asChild>
                  <Link href="/account/" className="dropdown-item">
                    <UserRound size={16} />
                    حساب کاربری
                  </Link>
                </Dropdown.Item>
                <Dropdown.Separator className="separator" />
                <Dropdown.Item
                  className="dropdown-item destructive"
                  onSelect={async () => {
                    await api("/auth/logout", { method: "POST" });
                    await app.refresh();
                    router.replace("/login/");
                  }}
                >
                  <LogOut size={16} />
                  خروج از حساب
                </Dropdown.Item>
              </Dropdown.Content>
            </Dropdown.Portal>
          </Dropdown.Root>
        </div>
      </aside>
      <main className="main-shell">
        <div className="mobile-topbar">
          <button
            className="icon-button"
            aria-label="باز کردن منو"
            onClick={() => {
              setMobile(true);
              setCollapsed(false);
            }}
          >
            <PanelRightOpen size={21} />
          </button>
          <Brand small />
          <span>{app.branding.name}</span>
        </div>
        {collapsed && (
          <button
            className="expand-sidebar icon-button"
            aria-label="باز کردن منو"
            onClick={() => setCollapsed(false)}
          >
            <PanelRightOpen size={21} />
          </button>
        )}
        {path.startsWith("/admin") ||
        (isAdmin && path.startsWith("/knowledge")) ? (
          <AdminLayout>{children}</AdminLayout>
        ) : (
          children
        )}
      </main>
    </div>
  );
}
