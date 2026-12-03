"use client";
import type { ReactNode } from "react";
import { usePathname } from "next/navigation";
import Link from "next/link";
import {
  BookOpen,
  LayoutDashboard,
  Users,
  MessagesSquare,
  PlugZap,
  Workflow,
  ShieldCheck,
  Palette,
} from "lucide-react";
import { useApp } from "./context";
import { Empty, ThemeToggle } from "./ui";

const links = [
  ["/admin/", "نمای کلی", LayoutDashboard],
  ["/knowledge/", "پایگاه‌های دانش", BookOpen],
  ["/admin/users/", "کاربران و گروه‌ها", Users],
  ["/admin/chats/", "گفت‌وگوهای کاربران", MessagesSquare],
  ["/admin/connections/", "اتصال مدل‌ها", PlugZap],
  ["/admin/modules/", "مسیریابی و ابزارها", Workflow],
  ["/admin/sso/", "ورود سازمانی", ShieldCheck],
  ["/admin/branding/", "هویت و ظاهر", Palette],
] as const;
export function AdminLayout({ children }: { children: ReactNode }) {
  const { user } = useApp(),
    path = usePathname();
  if (user && user.role !== "admin")
    return (
      <div className="page">
        <Empty
          title="دسترسی محدود است"
          description="این بخش برای مدیر سامانه در دسترس است."
        />
      </div>
    );
  const isKnowledge = path.startsWith("/knowledge");
  return (
    <section className="settings-layout">
      <header className="settings-header">
        <div className="admin-container">
          <div className="section-eyebrow">
            <ShieldCheck size={15} />
            مدیریت سامانه
          </div>
          <div className="settings-controls">
            <nav className="admin-tabs" aria-label="تنظیمات سامانه">
              {links.map(([href, name, Icon]) => (
                <Link
                  key={href}
                  href={href}
                  className={
                    (
                      href === "/admin/"
                        ? path.replace(/\/$/, "") === "/admin"
                        : path.startsWith(href.replace(/\/$/, ""))
                    )
                      ? "active"
                      : ""
                  }
                >
                  <Icon size={16} />
                  {name}
                </Link>
              ))}
            </nav>
            <ThemeToggle />
          </div>
        </div>
      </header>
      {isKnowledge ? (
        children
      ) : (
        <div className="content-scroll">
          <div className="admin-container">{children}</div>
        </div>
      )}
    </section>
  );
}
