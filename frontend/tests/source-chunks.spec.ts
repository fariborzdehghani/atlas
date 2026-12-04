import { test, expect } from "@playwright/test";
import { appPath } from "./paths";

for (const viewport of [
  { name: "desktop", width: 1440, height: 950 },
  { name: "mobile", width: 390, height: 844 },
]) {
  test(`source and figure popups on ${viewport.name}`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize(viewport);
    if (viewport.name === "mobile")
      await page.addInitScript(() =>
        localStorage.setItem("atlas-theme", "dark"),
      );
    await page.route("**/api/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      let value: any = {};
      if (path.includes("/api/assets/")) {
        await route.fulfill({
          contentType: "image/svg+xml",
          body: '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="600"><rect width="900" height="600" fill="blue"/></svg>',
        });
        return;
      }
      if (path.endsWith("/public/branding")) value = { name: "Atlas" };
      else if (path.endsWith("/auth/me"))
        value = {
          user: { id: "u", name: "Engineer", role: "user", groups: [] },
          csrf: "test",
        };
      else if (path.endsWith("/models")) value = { models: [], modules: {} };
      else if (path.endsWith("/conversations"))
        value = [{ id: "chunks", title: "Nozzles" }];
      else if (path.endsWith("/conversations/chunks"))
        value = {
          id: "chunks",
          title: "Nozzles",
          messages: [
            {
              id: "answer",
              role: "assistant",
              content:
                "Grounded answer [۱، ٢]. Table detail [table:T:00001]. " +
                "Same table [T:00001]. Older citation [Pump manual.pdf, صفحه ۶]. " +
                "Part number [table:T:00002]. Unknown [table:T:99999]. " +
                "Figure [figure:F:00001]. Older [visual observation F:00001]. " +
                "Page [F:۰۰۰۰۱, صفحه ۵]. Unavailable [visual observation F:99999].",
              attributes: {
                status: "complete",
                assets: [
                  {
                    kind: "table",
                    reference: "T:00001",
                    title: "VIBROSWITCH",
                    headers: ["مشخصه", "مقدار"],
                    rows: [["نوع بازنشانی", "دستی"]],
                    total_rows: 3,
                    next_offset: 1,
                    source: { source_pdf: "Pump manual.pdf", source_page: 6 },
                  },
                  {
                    kind: "value",
                    reference: "T:00001",
                    header: "Reset type",
                    row_index: 0,
                    value: "Manual reset",
                  },
                  {
                    kind: "value",
                    table_id: "T:00002",
                    header: "Part number",
                    row_index: 2,
                    value: "SN".repeat(60),
                  },
                  {
                    kind: "figure",
                    reference: "F:00001",
                    title: "Pump drawing",
                    source: "Manual",
                    page: 5,
                  },
                ],
                sources: [
                  {
                    number: 1,
                    chunk_id: "chunk-a",
                    document_id: "manual",
                    title: "Pump document bundle",
                    source_title: "Original pump manual",
                    page: 6,
                    content:
                      "Axial inlet nozzle; upward discharge. Full chunk content beyond the preview.",
                    score: 0.812345,
                    score_kind: "cosine_similarity",
                    excerpt: "Axial inlet nozzle; upward discharge.",
                    excerpt_truncated: false,
                  },
                  {
                    number: 2,
                    chunk_id: "chunk-b",
                    document_id: "manual",
                    title: "Pump manual",
                    page: 7,
                    excerpt: "Nozzle connection requirements.",
                    excerpt_truncated: true,
                  },
                  {
                    number: 3,
                    chunk_id: "legacy",
                    document_id: "manual",
                    title: "Older pump manual",
                    page: 6,
                  },
                ],
              },
            },
          ],
        };
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(value),
      });
    });
    await page.goto(appPath("/?c=chunks"));
    const evidence = page.locator(".answer-evidence");
    const summary = evidence.locator(":scope > summary");
    await expect(summary).toContainText("جدول‌ها و مقادیر منبع");
    await expect(evidence.getByText("Manual reset")).not.toBeVisible();
    await expect(evidence.getByRole("link")).toHaveCount(0);
    const tableCitations = page.getByRole("button", {
      name: "مشاهده جدول منبع ۴",
      exact: true,
    });
    await expect(tableCitations).toHaveCount(3);
    await expect(page.locator(".markdown")).not.toContainText(
      /T:99999|Pump manual\.pdf/,
    );
    await tableCitations.last().focus();
    await page.keyboard.press("Enter");
    const tablePopup = page.getByRole("dialog");
    await expect(tablePopup).toHaveAccessibleName("VIBROSWITCH");
    await expect(tablePopup.getByText("Manual reset")).toBeVisible();
    await expect(
      tablePopup.getByRole("link", { name: "مشاهده جدول کامل" }),
    ).toHaveAttribute("href", /assets\/table\/\?ref=T%3A00001$/);
    await page.keyboard.press("Escape");
    await expect(tablePopup).toHaveCount(0);
    await page
      .getByRole("button", { name: "مشاهده جدول منبع ۵", exact: true })
      .click();
    await expect(tablePopup.getByText("SN".repeat(60))).toBeVisible();
    await page.keyboard.press("Escape");
    await evidence.screenshot({
      path: testInfo.outputPath("table-collapsed.png"),
    });
    await summary.focus();
    await page.keyboard.press("Enter");
    const card = evidence.locator("section").filter({ hasText: "VIBROSWITCH" });
    await expect(card.getByText("Pump manual.pdf")).toBeVisible();
    await expect(card.getByText("صفحه ۶")).toBeVisible();
    await expect(card.locator("dl")).toContainText("ردیف ۱");
    await expect(card.locator("dl")).toContainText("Manual reset");
    const legacy = evidence
      .locator("section")
      .filter({ hasText: "Part number" });
    await expect(legacy.getByText("SN".repeat(60))).toBeVisible();
    await expect(
      legacy.getByRole("link", { name: "مشاهده جدول کامل" }),
    ).toHaveAttribute("href", /assets\/table\/\?ref=T%3A00002$/);
    expect(await evidence.evaluate((el) => el.scrollWidth)).toBeLessThanOrEqual(
      await evidence.evaluate((el) => el.clientWidth),
    );
    const preview = card.locator(".answer-table-preview > summary");
    await expect(card.getByRole("table")).toHaveCount(0);
    await preview.click();
    await expect(card.getByRole("cell", { name: "دستی" })).toBeVisible();
    await expect(
      card.getByRole("link", { name: "مشاهده جدول کامل" }),
    ).toHaveAttribute("href", /assets\/table\/\?ref=T%3A00001$/);
    await card.screenshot({ path: testInfo.outputPath("table-expanded.png") });
    await summary.click();
    await expect(card.getByText("Manual reset")).not.toBeVisible();
    await page.getByRole("button", { name: /قطعه متن بازیابی‌شده/ }).click();
    await expect(page.locator(".source-card")).toHaveCount(3);
    await page.getByRole("button", { name: "مشاهده منبع ۲", exact: true }).click();
    await expect(page.locator(".chunk-content")).toHaveText("Nozzle connection requirements.");
    await page.keyboard.press("Escape");
    await expect(
      page.getByRole("button", { name: "مشاهده منبع ۱" }),
    ).toHaveAttribute("title", "Original pump manual");
    await expect(page.locator(".source-card").first()).toContainText(
      "Original pump manual",
    );
    await page.locator(".source-card").first().click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(
      page.getByRole("dialog").getByText("Original pump manual"),
    ).toBeVisible();
    await expect(page.locator(".chunk-content")).toContainText(
      "Full chunk content beyond the preview.",
    );
    await expect(page.getByText("0.812345")).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath("chunk-popup.png") });
    await page.locator(".chunk-technical summary").click();
    await expect(page.getByText("cosine_similarity")).toBeVisible();
    await expect(page).toHaveURL(/\?c=chunks$/);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await page.locator(".source-card").nth(1).click();
    await expect(page.locator(".chunk-content")).toHaveText(
      "Nozzle connection requirements.",
    );
    await expect(
      page.getByText("فقط بخشی از این قطعه در پاسخ قبلی ذخیره شده است."),
    ).toBeVisible();
    await page.getByRole("button", { name: "بستن", exact: true }).click();
    await page.locator(".source-card").nth(2).click();
    await expect(
      page.getByRole("dialog").getByText("Older pump manual"),
    ).toBeVisible();
    await expect(page.locator(".chunk-empty")).toBeVisible();
    await expect(page.locator(".chunk-technical dl")).not.toBeVisible();
    await page.screenshot({ path: testInfo.outputPath("legacy-popup.png") });
    await page.keyboard.press("Escape");
    await page.screenshot({ path: testInfo.outputPath("thumbnail.png") });
    const figureCitations = page.getByRole("button", {
      name: "مشاهده تصویر منبع ۶",
      exact: true,
    });
    await expect(figureCitations).toHaveCount(3);
    await expect(page.locator(".markdown")).not.toContainText(
      /F:00001|F:99999/,
    );
    await figureCitations.last().focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("dialog")).toHaveAccessibleName("Pump drawing");
    await expect(page.locator(".figure-viewer img")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await page
      .getByRole("button", { name: "نمایش بزرگ تصویر: Pump drawing" })
      .click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(page.locator(".figure-viewer img")).toBeVisible();
    await expect(page.locator(".figure-viewer img")).toHaveJSProperty(
      "naturalWidth",
      900,
    );
    const thumbnail = await page
      .locator(".figure-preview-button img")
      .boundingBox();
    const large = await page.locator(".figure-viewer img").boundingBox();
    expect(large!.width).toBeGreaterThan(thumbnail!.width);
    await page.getByRole("button", { name: "بستن", exact: true }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth > innerWidth,
      ),
    ).toBe(false);
  });
}

test("a single source opens directly from the selected conversation", async ({
  page,
}, testInfo) => {
  const title = "بازرسی سامانهٔ آب خنک‌کن";
  const sourceTitle = "برنامهٔ نگهداری برج خنک‌کن";
  const sourceText = "وضعیت توری ورودی و مسیر برگشت آب را ثبت کنید.";
  const conversation = { id: "cooling", title };
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname.split("/api/")[1];
    const responses: Record<string, unknown> = {
      "public/branding": { name: "اطلس", tagline: "دستیار دانش سازمانی" },
      "auth/me": {
        user: { id: "engineer", name: "نرگس حسینی", role: "editor", groups: [] },
        csrf: "test",
        studio_enabled: true,
      },
      models: {
        models: [{ id: "org", name: "دستیار سازمانی" }],
        default: "org",
        modules: {},
      },
      conversations: [conversation, { id: "shift", title: "تحویل شیفت تعمیرات" }],
      "conversations/cooling": {
        ...conversation,
        messages: [
          { id: "query", role: "user", content: "دستورالعمل بازرسی برج خنک‌کن کجاست؟", attributes: {} },
          {
            id: "answer",
            role: "assistant",
            content: "دستورالعمل در بخش نگهداری تجهیزات نوشته شده است. [1]",
            attributes: {
              status: "complete",
              sources: [{ number: 1, title: sourceTitle, page: 8, content: sourceText }],
            },
          },
        ],
      },
    };
    return route.fulfill({ json: responses[path] ?? {} });
  });

  await page.goto(appPath("/?c=cooling"));
  const selected = page.getByRole("link", { name: title });
  await expect(selected).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
  const source = page.getByRole("button", { name: new RegExp(sourceTitle) });
  await expect(source).toBeVisible();
  await expect(source).toContainText("صفحه ۸");
  await page.screenshot({ path: testInfo.outputPath("atlas-conversation-desktop.png") });

  await source.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog").getByText(sourceText)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(source).toBeFocused();
  await page.getByRole("link", { name: "گفت‌وگوی جدید" }).click();
  await expect(selected).not.toHaveAttribute("aria-current", "page");
});
