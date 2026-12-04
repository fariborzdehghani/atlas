import { expect, test, type Page } from "@playwright/test";
import { appPath } from "./paths";

const researchHistoryEnabled = process.env.NEXT_PUBLIC_RESEARCH_HISTORY === "true";

async function setup(page: Page, role: "admin" | "editor" | "user") {
  const reads: string[] = [];
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname.split("/api/")[1];
    const owner = { id: "operator", name: "کارشناس شیفت", username: "operator", chat_count: 1 };
    const chat = { id: "handover", title: "تحویل شیفت", updated_at: "2026-01-03T08:30:00Z" };
    const content: Record<string, unknown> = {
      "auth/me": { user: { id: "me", name: "Test", role, groups: [] }, csrf: "test" },
      "public/branding": { name: "اطلس", tagline: "", logo_url: "" },
      models: { models: [], default: "" }, conversations: [],
      "admin/overview": { users: 1, documents: 0, conversations: 1, queued: 0, audit: [], disk_free_gb: 10 },
      "admin/chats/users": [owner],
      "admin/chats/users/operator/conversations": { owner: owner.name, conversations: [chat] },
      "admin/chats/users/operator/conversations/handover": { owner: owner.name, ...chat, messages: [
        { id: "q", role: "user", content: "پرسش شیفت", created_at: chat.updated_at, attributes: {} },
        { id: "a", role: "assistant", content: "پاسخ ثبت‌شده", created_at: chat.updated_at, attributes: {
          research: [{ id: "files", kind: "files", title: "بررسی فایل‌های تحویل شیفت", detail: "", state: "complete", started_at: chat.updated_at }],
        } },
      ] },
    };
    if (path.startsWith("admin/chats/")) {
      reads.push(path);
      expect(route.request().method()).toBe("GET");
    }
    await route.fulfill({ json: content[path] ?? {} });
  });
  return reads;
}

test("admin opens a user's transcript from the settings tabs and returns to their chat list", async ({ page }) => {
  await setup(page, "admin");
  await page.goto(appPath("/"));
  const sidebar = page.getByRole("navigation", { name: "منوی اصلی" });
  await expect(sidebar.getByRole("link", { name: "تنظیمات" })).toHaveCount(0);
  await expect(sidebar.getByRole("link", { name: "گفت‌وگوهای کاربران" })).toHaveCount(0);
  await page.getByRole("link", { name: "تنظیمات" }).click();
  const tab = page.getByRole("navigation", { name: "تنظیمات سامانه" }).getByRole("link", { name: "گفت‌وگوهای کاربران" });
  await tab.click();
  await expect(tab).toHaveAttribute("aria-current", "page");
  await page.getByRole("searchbox", { name: "جست‌وجوی نام یا نام کاربری" }).fill("operator");
  await page.getByRole("link", { name: /کارشناس شیفت/ }).click();
  await page.getByRole("link", { name: /تحویل شیفت/ }).click();
  await expect(page.getByText("پرسش شیفت", { exact: true })).toBeVisible();
  await expect(page.getByText("پاسخ ثبت‌شده", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "ویرایش پیام" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "تولید دوباره پاسخ" })).toHaveCount(0);
  const historyButton = page.getByRole("button", { name: "روند بررسی", exact: true });
  const panel = page.getByRole("dialog", { name: "روند بررسی این پاسخ" });
  await expect(historyButton).toHaveCount(researchHistoryEnabled ? 1 : 0);
  await expect(panel).toHaveCount(0);
  if (researchHistoryEnabled) {
    await historyButton.click();
    await expect(panel.getByText("بررسی فایل‌های تحویل شیفت")).toBeVisible();
    await panel.getByRole("button", { name: "بستن روند بررسی" }).click();
    await expect(historyButton).toBeFocused();
  }
  await page.getByRole("link", { name: "بازگشت" }).click();
  await expect(page.getByRole("heading", { name: "گفت‌وگوهای کارشناس شیفت" })).toBeVisible();
});

test("a regular user opening an admin transcript URL never loads the transcript", async ({ page }) => {
  const reads = await setup(page, "user");
  await page.goto(appPath("/admin/chats/?user=operator&chat=handover"));
  await expect(page.getByRole("heading", { name: "دسترسی محدود است" })).toBeVisible();
  await expect(page.getByRole("link", { name: "گفت‌وگوهای کاربران" })).toHaveCount(0);
  await expect(page.locator(".main-nav a[href$='/knowledge/']")).toHaveCount(0);
  expect(reads).toEqual([]);
});

test("knowledge editors retain the knowledge-base sidebar link", async ({ page }) => {
  await setup(page, "editor");
  await page.goto(appPath("/account/"));
  await expect(page.getByRole("navigation", { name: "منوی اصلی" })
    .getByRole("link", { name: "پایگاه‌های دانش" })).toBeVisible();
});
