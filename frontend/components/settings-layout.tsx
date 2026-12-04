"use client";
import type { ReactNode } from "react";
import { usePathname } from "next/navigation";
import Link from "next/link";
import {
  BookOpen,
  LayoutDashboard,
  MessagesSquare,
  Users,
  PlugZap,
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
  ["/admin/connections/", "اتصال مدل‌ها و مسیریابی", PlugZap],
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
        <div className="admin-container settings-controls">
          <nav className="admin-tabs" aria-label="تنظیمات سامانه">
            {links.map(([href, name, Icon]) => {
              const route = href.slice(0, -1);
              const active = path === route || (
                href !== "/admin/" && path.startsWith(href)
              );
              return (
                <Link
                  key={href}
                  href={href}
                  className={active ? "active" : undefined}
                  aria-current={active ? "page" : undefined}
                >
                  <Icon size={16} aria-hidden="true" />
                  {name}
                </Link>
              );
            })}
          </nav>
          <ThemeToggle />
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
