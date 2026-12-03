import { expect, test, type Page } from "@playwright/test";
import { appPath } from "./paths";

async function setup(page: Page, role: "admin" | "editor" | "user") {
  const reads: string[] = [];
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname.split("/api/")[1];
    const owner = { id: "operator", name: "کارشناس شیفت", username: "operator", email: "ops@example.test", chat_count: 1 };
    const chat = { id: "handover", title: "تحویل شیفت", updated_at: "2026-01-03T08:30:00Z" };
    const content: Record<string, unknown> = {
      "auth/me": { user: { id: "me", name: "Test", role, groups: [] }, csrf: "test" },
      "public/branding": { name: "اطلس", tagline: "", logo_url: "" },
      models: { models: [], default: "" }, conversations: [],
      "admin/chats/users": [owner],
      "admin/chats/users/operator/conversations": { owner: owner.name, conversations: [chat] },
      "admin/chats/users/operator/conversations/handover": { owner: owner.name, ...chat, messages: [
        { id: "q", role: "user", content: "پرسش شیفت", created_at: chat.updated_at, attributes: {} },
        { id: "a", role: "assistant", content: "پاسخ ثبت‌شده", created_at: chat.updated_at, attributes: {} },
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

test("admin opens a user's transcript from the sidebar and returns to their chat list", async ({ page }) => {
  await setup(page, "admin");
  await page.goto(appPath("/account/"));
  await page.getByRole("navigation", { name: "منوی اصلی" }).getByRole("link", { name: "گفت‌وگوهای کاربران" }).click();
  await page.getByRole("searchbox").fill("ops@example");
  await page.getByRole("link", { name: /کارشناس شیفت/ }).click();
  await page.getByRole("link", { name: /تحویل شیفت/ }).click();
  await expect(page.getByText("پرسش شیفت", { exact: true })).toBeVisible();
  await expect(page.getByText("پاسخ ثبت‌شده", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "ویرایش پیام" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "تولید دوباره پاسخ" })).toHaveCount(0);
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
