import { appPath, basePath } from "./paths";
import { test, expect } from "@playwright/test";

const researchHistoryEnabled = process.env.NEXT_PUBLIC_RESEARCH_HISTORY === "true";

test.beforeEach(async ({ page }) => {
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let value: any = {};
    if (path.endsWith("/public/branding"))
      value = {
        name: "اطلس",
        tagline: "دستیار دانش سازمانی",
        logo_url: "",
      };
    else if (path.endsWith("/auth/me"))
      value = {
        user: {
          id: "u1",
          name: "کارشناس تعمیرات",
          email: "engineer@example.test",
          role: "user",
          groups: [],
        },
        csrf: "csrf",
        studio_enabled: true,
      };
    else if (path.endsWith("/models"))
      value = {
        models: [{ id: "plant", name: "دستیار سازمانی" }],
        default: "plant",
        modules: { router: true, tables: true, figures: true },
      };
    else if (path.endsWith("/conversations"))
      value =
        route.request().method() === "POST"
          ? { id: "c1", title: "پرسش سازمانی" }
          : [];
    else if (path.endsWith("/messages")) {
      const events = [
        [
          "meta",
          {
            question_id: "persisted-question",
            answer_id: "persisted-answer",
            title: "پرسش سازمانی",
          },
        ],
        ["sources", { sources: [] }],
        ["token", { text: "پاسخ " }],
        ["token", { text: "سازمانی" }],
        ["done", { id: "persisted-answer" }],
      ];
      await route.fulfill({
        contentType: "text/event-stream",
        body: events
          .map(
            ([kind, data]) =>
              `event: ${kind}\ndata: ${JSON.stringify(data)}\n\n`,
          )
          .join(""),
      });
      return;
    } else if (path.endsWith("/conversations/c1"))
      value = { id: "c1", title: "پرسش سازمانی", messages: [] };
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(value),
    });
  });
});

test("knowledge home fits Chrome and keeps Studio unavailable", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 619 });
  await page.route("**/api/auth/me", (route) => route.fulfill({ json: {
    user: { id: "reader", name: "کارشناس", role: "user", groups: [] },
    csrf: "csrf",
    studio_enabled: false,
  } }));
  await page.goto(appPath("/"));
  await expect(page.getByRole("heading", { name: "از دانش سازمانی بپرسید" })).toBeVisible();
  await expect(page.getByRole("link", { name: /منابع دانش/ })).toHaveAttribute("href", appPath("/knowledge/"));
  await expect(page.getByRole("link", { name: "استودیو" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "ساخت خروجی", exact: true })).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "پیام شما" })).toBeInViewport({ ratio: 1 });
  await page.evaluate(() => document.fonts.ready);
  for (const selector of ["html", ".chat-scroll"]) {
    await expect.poll(() => page.locator(selector).evaluate(
      (element) => element.scrollHeight - element.clientHeight,
    )).toBe(0);
  }
  await page.getByRole("button", { name: /گزارش مستند/ }).click();
  await expect(page.getByRole("textbox", { name: "پیام شما" })).toHaveValue(/گزارش مستند/);
  await expect(page.getByRole("textbox", { name: "پیام شما" })).toBeFocused();
  await page.goto(appPath("/studio/"));
  await expect(page.getByRole("heading", { name: "استودیو موقتاً در دسترس نیست" })).toBeVisible();
  await expect(page.getByRole("link", { name: "بازگشت به صفحه اصلی" })).toBeVisible();
});
test("streamed tokens survive replacement of optimistic message IDs", async ({
  page,
}) => {
  await page.goto(appPath("/"));
  await page.getByRole("heading", { name: "از دانش سازمانی بپرسید" }).waitFor();
  await page.getByRole("textbox", { name: "پیام شما" }).fill("راهنمایی‌ام کن");
  await page.getByRole("button", { name: "ارسال پیام", exact: true }).click();
  await expect(page.locator(".message-assistant .markdown")).toHaveText(
    "پاسخ سازمانی",
  );
  await expect(
    page.locator(".message-assistant").getByText("دستیار شما"),
  ).toHaveCount(0);
  await page.getByRole("link", { name: /گفت‌وگوی جدید/ }).click();
  await expect(page.locator(".message-assistant")).toHaveCount(0);
});

test("engineering measurements flow left to right inside a Persian reply", async ({ page }) => {
  await page.route("**/api/conversations/c1", (route) => route.fulfill({
    json: {
      id: "c1",
      messages: [{
        id: "answer",
        role: "assistant",
        content: "ظرفیت مخزن TK-4501 A برابر **64,700** m³ و ارتفاع آن 24.1 **m** است [1].\n\n"
          + "برای مقادیر **۲۴٫۱ m** و 120 m³/h به متن مراجعه کنید. نمونهٔ کد: `24.1 m`.",
        attributes: { sources: [{ number: 1, title: "مشخصات مخزن" }] },
      }],
    },
  }));
  await page.goto(appPath("/?c=c1"));
  const answer = page.locator(".message-assistant .markdown");
  await expect(answer).toHaveCSS("direction", "rtl");
  const measurements = answer.locator("bdi.measurement[dir=ltr]");
  await expect(measurements).toHaveText(["۶۴,۷۰۰ m³", "۲۴.۱ m", "۲۴٫۱ m", "۱۲۰ m³/h"]);
  await expect(measurements.nth(0).locator("strong")).toHaveText("۶۴,۷۰۰");
  await expect(measurements.nth(1).locator("strong")).toHaveText("m");
  await expect(answer.locator("code")).toHaveText("24.1 m");
  await expect(answer.getByRole("button", { name: "مشاهده منبع ۱" })).toBeVisible();
  const inVisualOrder = await measurements.evaluateAll((elements) => elements.every((element) => {
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    const first = walker.nextNode() as Text;
    let last = first;
    while (walker.nextNode()) last = walker.currentNode as Text;
    const range = document.createRange();
    range.setStart(first, 0);
    range.setEnd(first, 1);
    const number = range.getBoundingClientRect();
    range.setStart(last, last.length - 1);
    range.setEnd(last, last.length);
    const unit = range.getBoundingClientRect();
    return number.right < unit.left && number.top < unit.bottom && unit.top < number.bottom;
  }));
  expect(inVisualOrder).toBe(true);
});

test("Persian replies display numeric dates in year-month-day order", async ({ page }, testInfo) => {
  await page.route("**/api/conversations/c1", (route) => route.fulfill({
    json: {
      id: "c1",
      messages: [{
        id: "dates",
        role: "assistant",
        content: "جلسه 218 مورخ **03/12**/1404 برگزار شد [1]. تاریخ‌های قبلی ۱۴۰۲/08/01 و 17/٠٨/1400 هستند.\n\n"
          + "1. تاریخ ثبت 1404-12-05 ساعت **09**:42:05 است.\n2. پرونده TK-4501 با کد `03/12/1404` ثبت شد.",
        attributes: { sources: [{ number: 1, title: "صورتجلسه" }] },
      }, {
        id: "english-date",
        role: "assistant",
        content: "The request was filed on 2026-12-04.",
        attributes: {},
      }],
    },
  }));
  await page.goto(appPath("/?c=c1"));
  const answer = page.locator(".message-assistant .markdown").first();
  const dates = answer.locator("bdi.answer-date[dir=ltr]");
  await expect(dates).toHaveText(["۱۴۰۴/۱۲/۰۳", "۱۴۰۲/۰۸/۰۱", "۱۴۰۰/۰۸/۱۷", "۱۴۰۴-۱۲-۰۵"]);
  await expect(answer.locator("bdi.answer-time[dir=ltr]")).toHaveText("۰۹:۴۲:۰۵");
  await expect(answer).toContainText("جلسه ۲۱۸");
  await expect(answer).toContainText("TK-4501");
  await expect(answer.locator("code")).toHaveText("03/12/1404");
  await expect(answer.locator("ol")).toHaveCSS("list-style-type", "persian");
  await expect(answer.getByRole("button", { name: "مشاهده منبع ۱" })).toBeVisible();
  await expect(page.locator(".message-assistant .markdown").last()).toHaveText("The request was filed on 2026-12-04.");

  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await dates.first().scrollIntoViewIfNeeded();
    const ordered = await dates.evaluateAll((elements) => elements.every((element) => {
      const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      const first = walker.nextNode() as Text;
      let last = first;
      while (walker.nextNode()) last = walker.currentNode as Text;
      const range = document.createRange();
      range.setStart(first, 0);
      range.setEnd(first, 1);
      const year = range.getBoundingClientRect();
      range.setStart(last, last.length - 1);
      range.setEnd(last, last.length);
      const day = range.getBoundingClientRect();
      return year.right < day.left && year.top < day.bottom && day.top < year.bottom;
    }));
    expect(ordered).toBe(true);
    await page.screenshot({ path: testInfo.outputPath(`persian-dates-${width}.png`), animations: "disabled" });
  }
});

test("comprehensive system dates render in the solar calendar in prose and tables", async ({ page }) => {
  await page.route("**/api/conversations/c1", (route) => route.fulfill({
    json: { id: "c1", messages: [{
      id: "legacy-date", role: "assistant", attributes: { routing_mode: "erp" },
      content: "مهلت این درخواست ۲۰۲۶-۱۲-۰۵ بود. ثبت قبلی ۱۴۰۵/۰۹/۱۴ ۲۲:۰۸ انجام شد.\n\n"
        + "| مرحله | زمان |\n| --- | --- |\n| تحویل | **۲۰۲۶-۱۲-۰۵ ۲۲:۱۵:۴۵ UTC** |",
    }] },
  }));
  await page.goto(appPath("/?c=c1"));
  const answer = page.locator(".message-assistant .markdown");
  await expect(answer.locator("bdi.answer-date[dir=ltr]")).toHaveText([
    "۱۴۰۵/۰۹/۱۴", "۱۴۰۵/۰۹/۱۴", "۱۴۰۵/۰۹/۱۵، ۰۱:۴۵:۴۵",
  ]);
  await expect(answer.locator("bdi.answer-time[dir=ltr]")).toHaveText("۲۲:۰۸");
  await expect(answer.locator("td").last()).toHaveText("۱۴۰۵/۰۹/۱۵، ۰۱:۴۵:۴۵");
});

for (const width of [1440, 390]) {
  test(`chat scrollbar reaches the bottom and keeps replies above a growing composer at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 950 });
    await page.route("**/api/conversations/c1", (route) =>
      route.fulfill({
        json: {
          id: "c1",
          messages: Array.from({ length: 30 }, (_, index) => ({
            id: "reply-" + index,
            role: "assistant",
            content: "پاسخ سازمانی " + (index + 1),
            attributes: {},
          })),
        },
      }),
    );
    await page.goto(appPath("/?c=c1"));
    const replies = page.locator(".message-assistant");
    await expect(replies).toHaveCount(30);
    const scroll = page.locator(".chat-scroll");
    const header = page.locator(".chat-topbar");
    const composer = page.locator(".composer-area");
    const endDistance = () =>
      scroll.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop);
    const frame = (await scroll.boundingBox())!;
    const topBar = (await header.boundingBox())!;
    const bottomBar = (await composer.boundingBox())!;
    expect(frame.y).toBeCloseTo(topBar.y, 0);
    expect(frame.y + frame.height).toBeCloseTo(bottomBar.y + bottomBar.height, 0);
    expect(bottomBar.y + bottomBar.height).toBeCloseTo(page.viewportSize()!.height, 0);
    await expect(composer).toHaveCount(1);
    await expect.poll(endDistance).toBeLessThan(2);

    await scroll.evaluate((el) => el.scrollTo({ top: 0, behavior: "instant" }));
    const jump = page.getByRole("button", { name: "رفتن به آخر گفت‌وگو" });
    await expect(jump).toBeVisible();
    expect((await replies.first().boundingBox())!.y).toBeGreaterThan(topBar.y + topBar.height);
    expect((await header.boundingBox())!.y).toBe(topBar.y);
    expect((await composer.boundingBox())!.y).toBe(bottomBar.y);
    await jump.click();
    await expect.poll(endDistance).toBeLessThan(2);

    await page.getByRole("textbox", { name: "پیام شما" }).fill("پیام آزمایشی\n".repeat(7));
    await expect.poll(async () => (await composer.boundingBox())!.height).toBeGreaterThan(bottomBar.height);
    await expect.poll(endDistance).toBeLessThan(2);
    const resizedFrame = (await scroll.boundingBox())!;
    const resizedComposer = (await composer.boundingBox())!;
    expect(resizedFrame.y + resizedFrame.height).toBeCloseTo(resizedComposer.y + resizedComposer.height, 0);
    const lastReply = (await replies.last().boundingBox())!;
    expect(lastReply.y + lastReply.height).toBeLessThan(resizedComposer.y);
    await page.screenshot({ path: testInfo.outputPath("chat-scrollbar-composer.png") });

    await page.getByRole("textbox", { name: "پیام شما" }).fill("");
    await expect.poll(async () => (await composer.boundingBox())!.height).toBeCloseTo(bottomBar.height, 0);
    await expect.poll(endDistance).toBeLessThan(2);
    const finalReply = (await replies.last().boundingBox())!;
    expect(finalReply.y + finalReply.height).toBeLessThan((await composer.boundingBox())!.y);
  });
}
test("the chat composer sends questions without mode or knowledge controls", async ({
  page,
}) => {
  await page.goto(appPath("/"));
  await expect(page.getByRole("combobox", { name: "حالت پاسخ‌گویی" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "دانش سازمانی", exact: true })).toHaveCount(0);
  await page
    .getByRole("textbox", { name: "پیام شما" })
    .fill("نقشه پمپ را بررسی کن");
  const request = page.waitForRequest("**/messages");
  await page.getByRole("button", { name: "ارسال پیام", exact: true }).click();
  const body = (await request).postDataJSON();
  expect(body).not.toHaveProperty("mode");
  expect(body).not.toHaveProperty("knowledge");
  expect(body).not.toHaveProperty("artifact");
  await expect(page.locator(".message-assistant .markdown")).toHaveText(
    "پاسخ سازمانی",
  );
  await expect(page.locator(".stream-status")).toHaveCount(0);
});

test("opening a saved conversation defaults to organizational knowledge for the next question", async ({ page }) => {
  await page.route("**/api/conversations/c1", (route) =>
    route.fulfill({
      json: {
        id: "c1",
        messages: [{
          id: "previous-question",
          role: "user",
          content: "پرسش قبلی",
          attributes: { knowledge: false },
        }],
      },
    }),
  );
  await page.goto(appPath("/?c=c1"));
  await expect(page.getByText("پرسش قبلی")).toBeVisible();
  await expect(page.getByRole("button", { name: "دانش سازمانی", exact: true })).toHaveCount(0);
  await page.getByRole("textbox", { name: "پیام شما" }).fill("مدرک مرتبط را پیدا کن");
  const request = page.waitForRequest("**/messages");
  await page.getByRole("button", { name: "ارسال پیام", exact: true }).click();
  expect((await request).postDataJSON()).not.toHaveProperty("knowledge");
  await expect(page.locator(".message-assistant .markdown")).toHaveText("پاسخ سازمانی");

});

test("answer text is visible as each token arrives", async ({ page }) => {
  await page.addInitScript(() => {
    const fetchDefault = window.fetch;
    const encoder = new TextEncoder();
    window.fetch = (input, init) => {
      if (!String(input).endsWith("/messages")) return fetchDefault(input, init);
      return Promise.resolve(new Response(new ReadableStream({
        start(controller) {
          const send = (kind: string, value: object) => controller.enqueue(encoder.encode(
            `event: ${kind}\ndata: ${JSON.stringify(value)}\n\n`,
          ));
          send("meta", { question_id: "q-live", answer_id: "a-live" });
          send("token", { text: "آغاز پاسخ" });
          (window as any).finishAnswer = () => {
            send("token", { text: " و ادامهٔ آن" });
            send("done", { id: "a-live" });
            controller.close();
          };
        },
      }), { headers: { "Content-Type": "text/event-stream" } }));
    };
  });
  await page.goto(appPath("/"));
  await page.getByRole("textbox", { name: "پیام شما" }).fill("پرسش برای بررسی پخش زنده");
  await page.getByRole("button", { name: "ارسال پیام", exact: true }).click();
  const answer = page.locator(".message-assistant .markdown");
  await expect(answer).toHaveText("آغاز پاسخ");
  await expect(page.getByRole("button", { name: "توقف تولید پاسخ" })).toBeVisible();
  await page.evaluate(() => (window as any).finishAnswer());
  await expect(answer).toHaveText("آغاز پاسخ و ادامهٔ آن");
});

test("downloads the original attachment from a saved chat message", async ({ page }) => {
  const filename = "راهنمای پمپ.md";
  await page.route("**/api/conversations/c1", (route) => route.fulfill({
    json: {
      id: "c1",
      messages: [{
        id: "prompt",
        role: "user",
        content: "این فایل را خلاصه کن",
        attributes: {
          attachments: ["original", "removed"],
          attachment_files: [{ id: "original", filename }],
        },
      }],
    },
  }));
  await page.route("**/api/documents/original/file", (route) => route.fulfill({
    contentType: "text/markdown",
    headers: { "Content-Disposition": "attachment; filename*=UTF-8''" + encodeURIComponent(filename) },
    body: "Original attachment",
  }));
  await page.goto(appPath("/?c=c1"));
  const link = page.getByRole("link", { name: "دانلود " + filename });
  await expect(link).toHaveAttribute("href", appPath("/api/documents/original/file"));
  await expect(page.getByText("۱ پیوست در دسترس نیست")).toBeVisible();
  const [download] = await Promise.all([page.waitForEvent("download"), link.click()]);
  expect(download.suggestedFilename()).toBe(filename);
  expect(await download.failure()).toBeNull();
});

for (const width of [1440, 390]) {
  test(`the sidebar opens a standalone Studio workspace at ${width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 950 });
    const prompt = "روند پایش پمپ گردش آب برای تیم تعمیرات را شرح بده. " +
      "در گزارش، دوره‌های بازدید، روش ثبت قرائت‌ها، نشانه‌های تغییر وضعیت و مراحل پیگیری موارد ثبت‌شده را از فایل منبع استخراج کن.";
    const queued = { id: "new-report", kind: "report", status: "queued", phase: "queued" };
    const processing = { ...queued, status: "processing", phase: "design" };
    const review = {
      ...queued, status: "review", phase: "review", title: "پیش‌نویس گزارش پایش",
      draft: { version: "v1", title: "پیش‌نویس گزارش پایش", subtitle: "", language: "fa", cover: [], sections: [] },
    };
    const ready = {
      ...queued, status: "ready", phase: "ready", title: "گزارش پایش پمپ",
      files: [{ name: "report.docx", label: "Word", preview: false, download: true }],
    };
    let created = false;
    let generating = true;
    let result: typeof review | typeof ready = review;
    let sourceReady = false;
    const recent = Array.from({ length: 18 }, (_, index) => ({
      id: `recent-${index}`, kind: ["slides", "report", "infographic", "mindmap"][index % 4],
      prompt: `مرور گزارش‌های بهره‌برداری ${index + 1}`,
    }));
    const source = { id: "source-1", filename: "pump-notes.txt", status: "queued" };
    const submission = { prompt, attachments: [{ id: source.id, filename: source.filename }], unavailable_attachments: 0 };
    await page.route("**/api/attachments", (route) => {
      const upload = route.request().postData();
      if (upload?.includes("filename=\"remove-me.txt\"")) {
        return route.fulfill({ json: { id: "removed-source", filename: "remove-me.txt", status: "ready" } });
      }
      expect(upload).toContain('filename="pump-notes.txt"');
      return route.fulfill({ json: source });
    });
    await page.route("**/api/documents/source-1", (route) =>
      route.fulfill({ json: { ...source, status: sourceReady ? "ready" : "processing" } }));
    await page.route("**/api/documents/source-1/file", (route) => route.fulfill({
      contentType: "text/plain",
      headers: { "Content-Disposition": `attachment; filename=${source.filename}` },
      body: "Pump source notes",
    }));
    await page.route("**/api/studio", (route) => {
      if (route.request().method() === "POST") {
        expect(route.request().postDataJSON()).toEqual({ artifact: "report", message: prompt, knowledge: false, attachments: [source.id] });
        created = true;
        return route.fulfill({ status: 201, json: queued });
      }
      return route.fulfill({ json: created ? [{ id: queued.id, kind: queued.kind, prompt }, ...recent] : recent });
    });
    await page.route(/\/api\/studio\/new-report(?:\?.*)?$/, (route) => {
      const job = generating ? processing : result;
      const includeSubmission = new URL(route.request().url()).searchParams.get("include_submission");
      return route.fulfill({ json: includeSubmission ? { ...job, submission } : job });
    });
    await page.route("**/api/studio/new-report/report-preview", (route) => route.fulfill({ json: {
      language: "fa",
      blocks: [
        { kind: "title", text: "پایش پمپ گردش آب" },
        { kind: "paragraph", text: "ثبت و بررسی قرائت‌های روزانه برای پیگیری وضعیت تجهیز" },
        { kind: "heading", text: "نتایج پایش" },
        { kind: "table", rows: [["شیفت", "فشار خروجی"], ["صبح", "۲٫۱ بار"]] },
      ],
    } }));
    const note = "جزئیات پایش را اضافه کن.";
    await page.route("**/api/studio/new-report/revise", (route) => {
      expect(route.request().postDataJSON()).toEqual({ version: "v1", message: note });
      result = { ...review, draft: { ...review.draft, version: "v2" } };
      return route.fulfill({ json: result });
    });
    await page.route("**/api/studio/new-report/approve", (route) => {
      expect(route.request().postDataJSON()).toEqual({ version: "v2" });
      result = ready;
      return route.fulfill({ json: result });
    });

    await page.goto(appPath("/"));
    if (width < 800) await page.getByRole("button", { name: "باز کردن منو" }).click();
    const nav = page.getByRole("navigation", { name: "منوی اصلی" });
    const studio = nav.getByRole("link", { name: "استودیو" });
    await expect(nav.getByRole("link").nth(0)).toHaveText("گفت‌وگوی جدید");
    await expect(nav.getByRole("link").nth(1)).toHaveText("استودیو");
    await studio.click();
    await expect(page).toHaveURL(appPath("/studio/"));
    await expect(studio).toHaveAttribute("aria-current", "page");
    const heading = page.locator(".chat-topbar");
    await expect(heading.getByRole("heading", { name: "استودیو", exact: true })).toBeVisible();
    if (width < 800) {
      await heading.getByRole("button", { name: "فعال کردن حالت تیره" }).click();
      await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    }
    await expect(page.getByRole("textbox", { name: "پیام شما" })).toHaveCount(0);
    await expect(page.getByRole("combobox")).toHaveCount(0);
    await expect(page.getByRole("radio")).toHaveCount(4);
    const scroll = page.locator(".chat-scroll");
    const footer = page.locator(".composer-area");
    const formats = page.getByRole("region", { name: "قالب خروجی" });
    const history = page.getByRole("region", { name: "خروجی‌های اخیر" });
    await expect(formats).toHaveClass(/\bpanel\b/);
    await expect(history).toHaveClass(/\bpanel\b/);
    await expect(history.getByRole("link")).toHaveCount(recent.length);
    const bar = (await heading.boundingBox())!;
    const body = (await scroll.boundingBox())!;
    const dock = (await footer.boundingBox())!;
    expect(body.y).toBeCloseTo(bar.y, 0);
    expect(body.y + body.height).toBeCloseTo(dock.y + dock.height, 0);
    expect(dock.y + dock.height).toBeCloseTo(950, 0);
    const canvas = await scroll.evaluate((el) => getComputedStyle(el).backgroundColor);
    await expect(heading).toHaveCSS("background-color", canvas);
    await expect(footer).toHaveCSS("background-color", canvas);
    if (width > 800) {
      const formatsTitle = (await formats.getByRole("heading").boundingBox())!;
      const historyTitle = (await history.getByRole("heading").boundingBox())!;
      expect((await formats.boundingBox())!.y).toBeCloseTo((await history.boundingBox())!.y, 0);
      expect(formatsTitle.y).toBeCloseTo(historyTitle.y, 0);
    }
    await scroll.evaluate((el) => el.scrollTo({ top: el.scrollHeight, behavior: "instant" }));
    await expect.poll(() => scroll.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    expect((await heading.boundingBox())!.y).toBe(bar.y);
    expect((await footer.boundingBox())!.y).toBe(dock.y);
    await scroll.evaluate((el) => el.scrollTo({ top: 0, behavior: "instant" }));

    await page.getByRole("radio", { name: "گزارش", exact: true }).check();
    await page.getByRole("button", { name: "استفاده از دانش سازمانی", pressed: true }).click();
    const input = footer.getByRole("textbox", { name: "موضوع و جزئیات خروجی" });
    await input.fill("P-204 گزارش پایش");
    await expect(input).toHaveCSS("direction", "rtl");
    await input.fill("سطر آزمایشی\n".repeat(5));
    await expect.poll(async () => (await footer.boundingBox())!.height).toBeGreaterThan(dock.height);
    await expect.poll(() => page.evaluate(() => {
      const scroll = document.querySelector<HTMLElement>(".chat-scroll")!;
      const footer = document.querySelector<HTMLElement>(".composer-area")!;
      return parseFloat(getComputedStyle(scroll).paddingBottom) === footer.offsetHeight;
    })).toBe(true);
    await input.fill(prompt);
    const fileInput = page.locator('input[type="file"]');
    await expect(page.getByRole("button", { name: "پیوست فایل" })).toBeVisible();
    await fileInput.setInputFiles({ name: "remove-me.txt", mimeType: "text/plain", buffer: Buffer.from("Unused") });
    await page.getByRole("button", { name: "حذف پیوست remove-me.txt" }).click();
    await fileInput.setInputFiles({ name: source.filename, mimeType: "text/plain", buffer: Buffer.from("Pump source notes") });
    const sourceList = page.getByRole("list", { name: "فایل‌های منبع" });
    await expect(sourceList).toContainText(source.filename);
    await expect(sourceList.getByRole("status")).toHaveText("در حال پردازش…");
    const submit = page.getByRole("button", { name: "ساخت پیش‌نویس" });
    await expect(submit).toBeDisabled();
    sourceReady = true;
    await expect(sourceList.getByRole("status")).toHaveText("آماده");
    await expect.poll(() => scroll.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
    const screenshot = testInfo.outputPath("studio-workspace.png");
    await page.screenshot({ path: screenshot });
    await testInfo.attach("Studio workspace", { path: screenshot, contentType: "image/png" });
    if (width > 800) await input.press("Enter");
    else await submit.click();
    await expect(page).toHaveURL(appPath("/studio/?job=new-report"));
    await expect(footer).toBeHidden();
    await expect(scroll).toHaveCSS("padding-bottom", "0px");
    await expect(page.getByRole("list", { name: "پیشرفت ساخت خروجی" })).toBeVisible();
    const summary = page.locator("summary").filter({ hasText: "متن درخواست و پیوست ها" });
    const requestDetails = page.locator("details").filter({ has: summary });
    const preview = summary.getByText(prompt, { exact: true });
    const originalPrompt = requestDetails.locator("p").filter({ hasText: prompt });
    const originalSource = requestDetails.getByRole("link", { name: `دانلود ${source.filename}` });
    await expect(summary).toBeVisible();
    await expect(requestDetails).toHaveJSProperty("open", false);
    await expect(preview).toBeVisible();
    await expect(preview).toHaveCSS("text-overflow", "ellipsis");
    expect(await preview.evaluate((el) => el.scrollWidth)).toBeGreaterThan(await preview.evaluate((el) => el.clientWidth));
    await expect(originalPrompt).toBeHidden();
    const previewScreenshot = testInfo.outputPath("studio-submission-preview.png");
    await requestDetails.screenshot({ path: previewScreenshot });
    await testInfo.attach("Collapsed Studio request", { path: previewScreenshot, contentType: "image/png" });
    await summary.click();
    await expect(preview).toBeHidden();
    await expect(originalPrompt).toBeVisible();
    await expect(originalSource).toHaveAttribute("href", appPath("/api/documents/source-1/file"));
    const requestScreenshot = testInfo.outputPath("studio-submission.png");
    await page.screenshot({ path: requestScreenshot });
    await testInfo.attach("Studio submission during generation", { path: requestScreenshot, contentType: "image/png" });
    const [download] = await Promise.all([page.waitForEvent("download"), originalSource.click()]);
    expect(download.suggestedFilename()).toBe(source.filename);
    expect(await download.failure()).toBeNull();
    generating = false;
    await page.getByRole("button", { name: "درخواست اصلاح", exact: true }).click();
    const revision = footer.getByRole("textbox", { name: /درخواست اصلاح/ });
    await expect(revision).toBeFocused();
    await expect(revision).toHaveCSS("direction", "rtl");
    await revision.fill(note);
    await page.getByRole("button", { name: "ارسال اصلاح", exact: true }).click();
    await page.getByRole("button", { name: "تأیید و ساخت فایل", exact: true }).click();
    await expect(page.getByRole("heading", { name: ready.title })).toBeVisible();
    const word = page.getByRole("link", { name: "Word", exact: true });
    await expect(word).toHaveAttribute("href", appPath("/api/studio/new-report/files/report.docx"));
    const report = page.getByRole("region", { name: "پیش‌نمایش گزارش" });
    await expect(report.getByRole("columnheader", { name: "فشار خروجی" })).toBeVisible();
    expect((await word.boundingBox())!.y).toBeLessThan((await report.boundingBox())!.y);
    const reportScreenshot = testInfo.outputPath("studio-report-preview.png");
    await report.screenshot({ path: reportScreenshot });
    await testInfo.attach("Studio report preview", { path: reportScreenshot, contentType: "image/png" });
    await expect(heading.getByRole("link", { name: "خروجی جدید" })).toHaveCount(0);
    await history.getByRole("link", { name: "خروجی جدید" }).click();
    await expect(page).toHaveURL(appPath("/studio/"));
    await page.getByRole("link", { name: prompt }).click();
    await expect(page).toHaveURL(appPath("/studio/?job=new-report"));
    await page.reload();
    await expect(page.getByRole("heading", { name: ready.title })).toBeVisible();
    await expect(requestDetails).toHaveJSProperty("open", false);
  });
}

test("Studio is opt-in for one turn, keeps ready downloads and leaves RAG available", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 730 });
  const queued = { id: "studio-briefing", kind: "infographic", status: "queued", phase: "queued" };
  const ready = {
    ...queued, status: "ready", phase: "ready", title: "پایش پمپ گردش آب",
    files: [{ name: "infographic.pdf", label: "PDF", preview: false, download: true }],
    sources: [{ label: "S1", title: "گزارش پایش", page: 2 }],
  };
  await page.route("**/api/studio/studio-briefing", (route) => route.fulfill({ json: ready }));
  await page.route("**/api/conversations/c1", (route) => route.fulfill({ json: {
    id: "c1", messages: [{ id: queued.id, role: "assistant", content: "", attributes: { studio: ready } }],
  } }));
  await page.route("**/api/conversations/c1/messages", (route) => {
    if (!route.request().postDataJSON().artifact) return route.fallback();
    const meta = { question_id: "question-artifact", answer_id: queued.id };
    const events = [["meta", meta], ["studio", queued], ["done", { id: queued.id }]];
    return route.fulfill({ contentType: "text/event-stream", body: events.map(([name, data]) =>
      "event: " + name + "\ndata: " + JSON.stringify(data) + "\n\n",
    ).join("") });
  });
  await page.goto(appPath("/"));
  const studio = page.getByRole("button", { name: "ساخت خروجی", exact: true });
  await studio.press("Space");
  await expect(page.getByRole("menuitem")).toHaveCount(4);
  await page.getByRole("menuitem", { name: /اینفوگرافیک/ }).click();
  const input = page.getByRole("textbox", { name: "پیام شما" });
  await input.fill("از گفت‌وگو اینفوگرافیک بساز");
  const exportRequest = page.waitForRequest("**/messages");
  await page.getByRole("button", { name: "ارسال پیام" }).click();
  expect((await exportRequest).postDataJSON()).toMatchObject({ artifact: "infographic" });
  await expect(studio).toBeVisible();
  await expect(page.getByRole("heading", { name: ready.title })).toBeVisible();
  await expect(page.getByRole("link", { name: "PDF" })).toHaveAttribute(
    "href", appPath("/api/studio/studio-briefing/files/infographic.pdf"),
  );
  await page.reload();
  await expect(page.getByRole("heading", { name: ready.title })).toBeVisible();
  const regenerate = page.getByRole("button", { name: "ساخت مجدد خروجی", exact: true });
  await expect(regenerate).toHaveText("");
  let finishRegeneration!: () => void;
  const regeneration = new Promise<void>((resolve) => { finishRegeneration = resolve; });
  await page.route("**/api/studio/studio-briefing/retry", async (route) => {
    await regeneration;
    await route.fulfill({ json: queued });
  });
  const regenerateRequest = page.waitForRequest("**/api/studio/studio-briefing/retry");
  await regenerate.click();
  expect((await regenerateRequest).method()).toBe("POST");
  await expect(page.getByRole("heading", { name: "در صف آماده‌سازی پیش‌نویس" })).toBeVisible();
  await expect(page.getByRole("list", { name: "پیشرفت ساخت خروجی" })).toContainText("در حال ثبت درخواست ساخت مجدد");
  await expect(page.getByRole("link", { name: "PDF", exact: true })).toHaveCount(0);
  await expect(regenerate).toHaveCount(0);
  finishRegeneration();
  await expect(regenerate).toBeVisible();
  await expect(page.getByRole("heading", { name: ready.title })).toBeVisible();
  await input.fill("حالا پرسش بعدی را بررسی کن");
  const ordinaryRequest = page.waitForRequest("**/messages");
  await page.getByRole("button", { name: "ارسال پیام" }).click();
  expect((await ordinaryRequest).postDataJSON()).not.toHaveProperty("artifact");
  await expect(page.locator(".message-assistant .markdown")).toHaveText("پاسخ سازمانی");
  expect(await page.locator("body").evaluate((el) => el.scrollWidth)).toBeLessThanOrEqual(390);
});

test("Studio can preview every exported slide", async ({ page }) => {
  const id = "studio-slide-deck";
  const studio = {
    id, kind: "slides", status: "ready", phase: "ready", title: "مرور اسناد", slide_count: 8,
    files: [
      { name: "presentation.pptx", label: "پاورپوینت", preview: false, download: true },
      ...Array.from({ length: 8 }, (_, index) => ({
        name: `slide-${index + 1}.png`, label: `اسلاید ${index + 1}`, preview: true, download: false,
        template: index === 0 ? "cover" : "spotlight",
      })),
    ],
  };
  await page.route("**/api/conversations/c1", (route) => route.fulfill({ json: {
    id: "c1", messages: [{ id, role: "assistant", content: "", attributes: { studio } }],
  } }));
  await page.goto(appPath("/?c=c1"));
  const slides = page.getByRole("region", { name: "پیش‌نمایش اسلایدها" });
  const download = page.getByRole("link", { name: "پاورپوینت", exact: true });
  await expect(slides).toBeVisible();
  expect((await download.boundingBox())!.y).toBeLessThan((await slides.boundingBox())!.y);
  const next = page.getByRole("button", { name: "اسلاید بعدی" });
  const previous = page.getByRole("button", { name: "اسلاید قبلی" });
  await expect(previous).toBeDisabled();
  await expect(page.getByText("اسلاید ۱ از ۸")).toBeVisible();
  await expect(page.getByText("جلد اصلی")).toBeVisible();
  for (let index = 1; index < 8; index++) await next.click();
  await expect(next).toBeDisabled();
  await expect(page.getByText("اسلاید ۸ از ۸")).toBeVisible();
  await expect(page.getByText("تمرکز بر موضوع")).toBeVisible();
  await expect(page.getByRole("link", { name: "نمایش اسلاید 8" })).toHaveAttribute(
    "href", appPath("/api/studio/" + id + "/files/slide-8.png"),
  );
  await previous.click();
  await expect(page.getByText("اسلاید ۷ از ۸")).toBeVisible();
});

for (const [kind, title, imageWidth, imageHeight] of [
  ["infographic", "اینفوگرافیک", 1120, 2200],
  ["mindmap", "نقشهٔ ذهنی", 1600, 840],
] as const) {
  test(`Studio shows the full ${kind} at its original aspect ratio and supports zoom`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 850 });
    const file = { name: kind + ".png", label: "تصویر PNG", preview: true, download: true };
    const job = { id: "graphic", kind, title: "مرور پایش", status: "ready", phase: "ready", files: [file] };
    await page.route("**/api/studio", (route) => route.fulfill({ json: [] }));
    await page.route(/\/api\/studio\/graphic(?:\?.*)?$/, (route) => route.fulfill({ json: job }));
    await page.route("**/api/studio/graphic/files/" + file.name, (route) => route.fulfill({
      contentType: "image/svg+xml",
      body: `<svg xmlns="http://www.w3.org/2000/svg" width="${imageWidth}" height="${imageHeight}"><rect width="100%" height="100%" fill="#eef4ff"/></svg>`,
    }));
    await page.goto(appPath("/studio/?job=graphic"));
    const viewer = page.getByRole("region", { name: "پیش‌نمایش " + title });
    const image = viewer.getByRole("img", { name: file.label });
    await expect.poll(() => image.evaluate((element: HTMLImageElement) => element.naturalWidth)).toBe(imageWidth);
    const frame = (await image.boundingBox())!;
    expect(frame.height / frame.width).toBeCloseTo(imageHeight / imageWidth, 2);
    const download = page.getByRole("link", { name: file.label, exact: true });
    expect((await download.boundingBox())!.y).toBeLessThan((await viewer.boundingBox())!.y);
    await viewer.getByRole("button", { name: "بزرگ‌نمایی" }).click();
    await expect.poll(async () => (await image.boundingBox())!.width).toBeGreaterThan(frame.width * 2);
    await viewer.getByRole("button", { name: "اندازهٔ متناسب" }).click();
    await expect.poll(async () => (await image.boundingBox())!.width).toBeCloseTo(frame.width, 0);
    expect(await page.locator("body").evaluate((element) => element.scrollWidth)).toBeLessThanOrEqual(390);
  });
}

for (const width of [390, 1440]) {
  test(`Studio reviews, revises and approves the current draft at ${width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 850 });
    const initial = {
      id: "studio-review", kind: "report", status: "review", phase: "review", title: "گزارش پایش پمپ",
      draft: {
        version: "v1", title: "گزارش پایش پمپ", subtitle: "مرور شرایط بهره‌برداری", language: "fa", cover: [],
        sections: [{
          title: "بازدید دوره‌ای",
          lines: [{ text: "وضعیت آب‌بندی در بازدید دوره‌ای ثبت می‌شود.", role: "fact", source: "S1" }],
          references: ["[S1] گزارش پایش"],
        }],
      },
    };
    const revisionText = "تمرکز گزارش را روی بازدید اپراتور بگذار.";
    const revised = {
      ...initial, feedback: [revisionText], title: "گزارش بازدید اپراتور",
      draft: { ...initial.draft, title: "گزارش بازدید اپراتور", version: "v2" },
    };
    let current: any = initial;
    const actions: { action: string; version: string; message?: string }[] = [];
    await page.route("**/api/conversations/c1", (route) => route.fulfill({ json: {
      id: "c1", messages: [{ id: current.id, role: "assistant", content: "", attributes: { studio: current } }],
    } }));
    await page.route("**/api/studio/studio-review", (route) => route.fulfill({ json: current }));
    await page.route("**/api/studio/studio-review/revise", (route) => {
      actions.push({ action: "revise", ...route.request().postDataJSON() });
      current = revised;
      return route.fulfill({ json: { id: initial.id, kind: initial.kind, status: "queued", phase: "queued" } });
    });
    await page.route("**/api/studio/studio-review/approve", (route) => {
      actions.push({ action: "approve", ...route.request().postDataJSON() });
      current = { id: initial.id, kind: initial.kind, status: "ready", phase: "ready", title: revised.title,
        files: [{ name: "report.docx", label: "گزارش Word", preview: false, download: true }] };
      return route.fulfill({ json: { id: initial.id, kind: initial.kind, status: "queued", phase: "render" } });
    });
    await page.goto(appPath("/?c=c1"));
    await expect(page.getByText("وضعیت آب‌بندی در بازدید دوره‌ای ثبت می‌شود.", { exact: false })).toBeVisible();
    await expect(page.getByRole("link", { name: "گزارش Word" })).toHaveCount(0);
    await page.getByRole("button", { name: "درخواست اصلاح" }).click();
    await expect(page.getByRole("button", { name: "تأیید و ساخت فایل" })).toBeDisabled();
    await page.getByRole("textbox", { name: "درخواست اصلاح پیش‌نویس" }).fill(revisionText);
    await page.getByRole("button", { name: "ارسال درخواست اصلاح" }).click();
    await expect(page.getByRole("heading", { name: revised.title })).toBeVisible();
    await expect(page.getByRole("link", { name: "گزارش Word" })).toHaveCount(0);
    expect(actions).toEqual([{ action: "revise", version: "v1", message: revisionText }]);
    await page.reload();
    await expect(page.getByRole("heading", { name: revised.title })).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath("studio-review.png") });
    expect(await page.locator("body").evaluate((el) => el.scrollWidth)).toBeLessThanOrEqual(width);
    await page.getByRole("button", { name: "تأیید و ساخت فایل" }).click();
    await expect(page.getByRole("link", { name: "گزارش Word" })).toBeVisible();
    expect(actions.at(-1)).toEqual({ action: "approve", version: "v2" });
  });
}

for (const width of [390, 1440]) {
  test(`Studio regeneration shows progress immediately and polls without reload at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 850 });
    const ready = { id: "retry-job", kind: "slides", status: "ready", phase: "ready", title: "خروجی قبلی",
      files: [{ name: "presentation.pptx", label: "پاورپوینت", preview: false, download: true }] };
    let current: any = ready;
    let reads = 0;
    let retries = 0;
    let accept!: () => void;
    const response = new Promise<void>((resolve) => { accept = resolve; });
    await page.route("**/api/conversations/c1", (route) => route.fulfill({ json: {
      id: "c1", messages: [{ id: ready.id, role: "assistant", content: "", attributes: { studio: ready } }],
    } }));
    await page.route("**/api/studio/retry-job", (route) => {
      reads++;
      return route.fulfill({ json: current });
    });
    await page.route("**/api/studio/retry-job/retry", async (route) => {
      retries++;
      await response;
      current = { id: ready.id, kind: "slides", status: "processing", phase: "research" };
      await route.fulfill({ json: current });
    });
    await page.goto(appPath("/?c=c1"));
    await page.getByRole("button", { name: "ساخت مجدد خروجی" }).click();
    await expect(page.getByRole("heading", { name: "در صف آماده‌سازی پیش‌نویس" })).toBeVisible();
    await expect(page.getByRole("list", { name: "پیشرفت ساخت خروجی" })).toContainText("در حال ثبت درخواست ساخت مجدد");
    await expect(page.getByRole("timer")).toBeVisible();
    await expect(page.getByRole("link", { name: "پاورپوینت", exact: true })).toHaveCount(0);
    // A slow POST must not let polling restore the previous ready result.
    await page.getByRole("textbox", { name: "پیام شما" }).fill("پرسش بعدی");
    await page.waitForTimeout(800);
    expect(reads).toBe(0);
    expect(retries).toBe(1);
    accept();
    await expect(page.getByRole("heading", { name: "در حال بررسی منابع" })).toBeVisible();
    await expect.poll(() => reads).toBeGreaterThan(0);
    current = { ...ready, title: "خروجی تازه" };
    await expect(page.getByRole("heading", { name: "خروجی تازه" })).toBeVisible();
    await expect(page.getByRole("timer")).toHaveCount(0);
    await expect(page.getByRole("link", { name: "پاورپوینت", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "ساخت مجدد خروجی" })).toBeVisible();
    expect(await page.locator("body").evaluate((el) => el.scrollWidth)).toBeLessThanOrEqual(width);
  });

  test(`Studio progress updates, survives reload and detects silence at ${width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 850 });
    const current = new Date("2026-11-24T10:00:00Z");
    await page.clock.install({ time: current });
    let job: any = {
      id: "progress-job", kind: "slides", status: "processing", phase: "research",
      progress: {
        started_at: new Date(+current - 12000).toISOString(), heartbeat_at: current.toISOString(),
        updates: [{ id: "files", text: "3 فایل برای بررسی انتخاب شد.", state: "complete" }],
      },
    };
    let disconnected = false;
    await page.route("**/api/studio/progress-job", (route) => disconnected
      ? route.abort("failed") : route.fulfill({ json: job }));
    await page.route("**/api/conversations/c1", (route) => route.fulfill({ json: {
      id: "c1", messages: [{ id: job.id, role: "assistant", content: "", attributes: { studio: job } }],
    } }));
    await page.goto(appPath("/?c=c1"));
    const updates = page.getByRole("list", { name: "پیشرفت ساخت خروجی" });
    const timer = page.getByRole("timer");
    await expect(updates).toContainText("۳ فایل برای بررسی انتخاب شد.");
    await expect(timer).toContainText("۱۲ ثانیه");
    job.progress.updates.push({ id: "chunks", text: "2 بخش مرتبط پیدا شد.", state: "complete" });
    await page.clock.runFor(1800);
    await expect(updates).toContainText("۲ بخش مرتبط پیدا شد.");
    await page.reload();
    await expect(updates).toContainText("۲ بخش مرتبط پیدا شد.");
    await expect(timer).not.toContainText(": ۰ ثانیه");
    await page.screenshot({ path: testInfo.outputPath("studio-progress.png") });
    expect(await page.locator("body").evaluate((el) => el.scrollWidth)).toBeLessThanOrEqual(width);
    await page.clock.runFor(22000);
    await expect(page.getByText(/مدتی است گزارش تازه‌ای/)).toBeVisible();
    job = { ...job, phase: "design", progress: { ...job.progress,
      heartbeat_at: new Date(+current + 25000).toISOString(),
      updates: [...job.progress.updates, { id: "design", text: "در حال تنظیم محتوا و چیدمان خروجی.", state: "running" }],
    } };
    await page.clock.runFor(1800);
    await expect(page.getByRole("heading", { name: "در حال طراحی محتوا" })).toBeVisible();
    await expect(updates).toContainText("در حال تنظیم محتوا و چیدمان خروجی.");
    await expect(page.getByText(/مدتی است گزارش تازه‌ای/)).toHaveCount(0);
    disconnected = true;
    await page.clock.runFor(1800);
    await expect(page.locator(".studio-card-error")).toBeVisible();
    disconnected = false;
    job = { ...job, status: "ready", phase: "ready", title: "خروجی آماده", files: [] };
    await page.clock.runFor(1800);
    await expect(page.getByRole("heading", { name: "خروجی آماده" })).toBeVisible();
    await expect(page.locator(".studio-card-error")).toHaveCount(0);
    await expect(timer).toHaveCount(0);
    await expect(updates).toHaveCount(0);
    await expect(page.getByRole("button", { name: "ساخت مجدد خروجی" })).toBeVisible();
  });
}

for (const status of ["error", "ready"]) {
  test(`Studio rebuilds a ${status} job with the selected chat model`, async ({ page }) => {
    const job = {
      id: "original-model", kind: "slides", status, phase: status,
      error: status === "error" ? "مدل قبلی در دسترس نیست." : undefined, model_id: "old-model",
    };
    await page.route("**/api/conversations/c1", (route) => route.fulfill({ json: {
      id: "c1", messages: [{ id: job.id, role: "assistant", content: "", attributes: { studio: job } }],
    } }));
    await page.route("**/api/studio/original-model", (route) => route.fulfill({ json: {
      ...job, status: "processing", phase: "research", model_id: "plant",
    } }));
    await page.route("**/api/studio/original-model/retry", (route) => route.fulfill({
      json: { ...job, status: "queued", phase: "queued", model_id: "plant" },
    }));
    await page.goto(appPath("/?c=c1"));
    const label = status === "error" ? "تلاش دوباره" : "ساخت مجدد خروجی با دستیار سازمانی";
    const [request] = await Promise.all([
      page.waitForRequest("**/api/studio/original-model/retry"),
      page.getByRole("button", { name: label, exact: true }).click(),
    ]);
    expect(request.postDataJSON()).toEqual({ model_id: "plant" });
  });
}

for (const accepted of [false, true]) {
  test(`Studio retry recovers from a failed response when accepted=${accepted}`, async ({ page }) => {
    const ready = { id: "failed-retry", kind: "report", status: "ready", phase: "ready", title: "گزارش قبلی", files: [] };
    let current: any = ready;
    await page.route("**/api/conversations/c1", (route) => route.fulfill({ json: {
      id: "c1", messages: [{ id: ready.id, role: "assistant", content: "", attributes: { studio: ready } }],
    } }));
    await page.route("**/api/studio/failed-retry", (route) => route.fulfill({ json: current }));
    await page.route("**/api/studio/failed-retry/retry", async (route) => {
      if (accepted) {
        current = { id: ready.id, kind: ready.kind, status: "processing", phase: "design" };
        await route.abort("failed");
      } else {
        await route.fulfill({ status: 409, json: { detail: "درخواست ساخت مجدد ثبت نشد." } });
      }
    });
    await page.goto(appPath("/?c=c1"));
    await page.getByRole("button", { name: "ساخت مجدد خروجی" }).click();
    await expect(page.locator(".studio-card-error")).toBeVisible();
    if (accepted) {
      await expect(page.getByRole("heading", { name: "در حال طراحی محتوا" })).toBeVisible();
      current = { ...ready, title: "گزارش تازه" };
      await expect(page.getByRole("heading", { name: "گزارش تازه" })).toBeVisible();
      await expect(page.locator(".studio-card-error")).toHaveCount(0);
    } else {
      await expect(page.getByRole("heading", { name: ready.title })).toBeVisible();
      await expect(page.getByRole("button", { name: "ساخت مجدد خروجی" })).toBeEnabled();
      await expect(page.getByRole("timer")).toHaveCount(0);
    }
  });
}

test("the user message copy button copies its original text", async ({
  context,
  page,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const text = "فشار پمپ را بررسی کن\nP-5010 [1]";
  await page.goto(appPath("/"));
  await page.getByRole("textbox", { name: "پیام شما" }).fill(text);
  await page.getByRole("button", { name: "ارسال پیام", exact: true }).click();

  const message = page.locator(".message-user");
  await message.hover();
  await expect(
    message.getByRole("button", { name: "ویرایش پیام" }),
  ).toBeVisible();
  const copy = message.getByRole("button", { name: "کپی پیام", exact: true });
  await copy.click();
  await expect(copy).toHaveAttribute("title", "پیام کپی شد");
  const clipboard = await page.evaluate(() => navigator.clipboard.readText());
  expect(clipboard.replace(/\r\n/g, "\n")).toBe(text);
});

const savedChat = { id: "c1", title: "فشار پمپ خوراک" };

test("the sidebar menu confirms deletion and restores focus on cancel", async ({
  page,
}) => {
  let deletions = 0;
  await page.route("**/api/conversations", (route) =>
    route.fulfill({ json: deletions ? [] : [savedChat] }),
  );
  await page.route("**/api/conversations/c1", (route) => {
    if (route.request().method() === "DELETE") deletions++;
    return route.fulfill({ json: { ...savedChat, messages: [] } });
  });
  await page.goto(appPath("/?c=c1"));
  const chat = page.getByRole("link", { name: savedChat.title });
  const options = page.getByRole("button", {
    name: "گزینه‌های گفت‌وگو: " + savedChat.title,
  });
  await expect(options).toHaveCSS("opacity", "0");
  await chat.hover();
  await expect(options).toHaveCSS("opacity", "1");
  await options.click();
  const remove = page.getByRole("menuitem", { name: "حذف گفت‌وگو" });
  await expect(remove).toBeVisible();
  const menu = page.getByRole("menu");
  await expect(menu).toHaveAttribute("data-side", "left");
  const bounds = (await menu.boundingBox())!;
  expect(bounds.x + bounds.width).toBeLessThanOrEqual(
    (await page.locator(".sidebar").boundingBox())!.x,
  );
  await page.keyboard.press("Escape");
  await expect(options).toBeFocused();

  await page.mouse.move(0, 0);
  await chat.focus();
  await page.keyboard.press("Tab");
  await expect(options).toBeFocused();
  await expect(options).toHaveCSS("opacity", "1");
  await page.keyboard.press("Enter");
  await expect(remove).toBeFocused();
  await page.keyboard.press("Enter");
  const confirm = page.getByRole("alertdialog", { name: "حذف گفت‌وگو؟" });
  const cancel = confirm.getByRole("button", { name: "انصراف" });
  await expect(cancel).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(options).toBeFocused();
  expect(deletions).toBe(0);

  await options.click();
  await remove.click();
  await confirm.getByRole("button", { name: "تأیید و ادامه" }).click();
  await expect(chat).toHaveCount(0);
  await expect(page).toHaveURL(/\?new=1$/);
  expect(deletions).toBe(1);
});

test.describe("touch chat history", () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 844 } });
  test("chat options are visible without hovering", async ({ page }) => {
    await page.route("**/api/conversations", (route) =>
      route.fulfill({ json: [savedChat] }),
    );
    await page.goto(appPath("/"));
    await page.getByRole("button", { name: "باز کردن منو", exact: true }).tap();
    const options = page.getByRole("button", {
      name: "گزینه‌های گفت‌وگو: " + savedChat.title,
    });
    await expect(options).toHaveCSS("opacity", "1");
    await options.tap();
    await expect(
      page.getByRole("menuitem", { name: "حذف گفت‌وگو" }),
    ).toBeVisible();
    await expect(page.getByRole("menu")).toHaveAttribute("data-side", "bottom");
  });
});

test("mobile sidebar opens and dismisses without horizontal overflow", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(appPath("/"));
  await page.getByRole("heading", { name: "از دانش سازمانی بپرسید" }).waitFor();
  await page.getByRole("button", { name: "باز کردن منو", exact: true }).click();
  await expect(page.locator(".app-shell")).toHaveClass(/mobile-open/);
  await page.locator(".mobile-close").click();
  await expect(page.locator(".app-shell")).not.toHaveClass(/mobile-open/);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth > innerWidth,
    ),
  ).toBe(false);
});

test("creating a conversation keeps a pending answer alive without a route navigation", async ({
  page,
}) => {
  const otherChat = { id: "c2", title: "گفت‌وگوی دیگر" };
  let created = false;
  await page.route("**/api/conversations", (route) => {
    if (route.request().method() === "POST") {
      created = true;
      return route.fulfill({ json: savedChat });
    }
    return route.fulfill({ json: created ? [savedChat, otherChat] : [otherChat] });
  });
  let started!: () => void;
  let finish!: () => void;
  const pending = new Promise<void>((resolve) => {
    started = resolve;
  });
  const released = new Promise<void>((resolve) => {
    finish = resolve;
  });
  await page.route("**/api/conversations/c1/messages", async (route) => {
    started();
    await released;
    await route.fulfill({
      contentType: "text/event-stream",
      body:
        'event: meta\ndata: {"question_id":"persisted-question","answer_id":"persisted-answer"}\n\n' +
        'event: token\ndata: {"text":"delayed answer"}\n\n' +
        "event: done\ndata: {}\n\n",
    });
  });
  await page.goto(appPath("/?new=1"));
  await page.getByRole("textbox").fill("Test delayed answer");
  const navigations: string[] = [];
  page.on("request", (request) => {
    if (
      request.isNavigationRequest() ||
      (request.headers()["rsc"] === "1" &&
        new URL(request.url()).searchParams.get("c") === "c1")
    )
      navigations.push(request.url());
  });
  await page.locator(".send-button").click();
  await pending;
  await expect(page).toHaveURL(/\?c=c1$/);
  const row = page.locator('.conversation-link[href$="?c=c1"]');
  await expect(row).toHaveAttribute("aria-busy", "true");
  await expect(row.locator(".spin")).toBeVisible();
  await expect(page.getByRole("link", { name: otherChat.title })).toHaveAttribute(
    "aria-busy",
    "false",
  );
  // A URL-only update must not fetch a new server-component tree during generation.
  expect(navigations).toEqual([]);
  finish();
  await expect(page.locator(".message-assistant .markdown")).toHaveText(
    "delayed answer",
  );
  await expect(row).toHaveAttribute("aria-busy", "false");
  await expect(row.locator(".spin")).toHaveCount(0);
});

test("stopping a reply clears the spinner from the saved chat", async ({ page }) => {
  await page.route("**/api/conversations", (route) =>
    route.fulfill({ json: [savedChat] }),
  );
  await page.route("**/api/conversations/c1/messages", () => {});
  await page.goto(appPath("/?c=c1"));
  await page.getByRole("textbox", { name: "پیام شما" }).fill("Test stop");
  await page.getByRole("button", { name: "ارسال پیام", exact: true }).click();
  const row = page.getByRole("link", { name: savedChat.title });
  await expect(row.locator(".spin")).toBeVisible();
  await page.locator(".stop-button").click();
  await expect(row).toHaveAttribute("aria-busy", "false");
  await expect(row.locator(".spin")).toHaveCount(0);
});

test("an empty interrupted answer remains visible and offers retry", async ({
  page,
}) => {
  await page.route("**/api/conversations/c1", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        id: "c1",
        messages: [
          { id: "question", role: "user", content: "Question", attributes: {} },
          {
            id: "answer",
            role: "assistant",
            content: "",
            attributes: { status: "stopped" },
          },
        ],
      }),
    }),
  );
  await page.goto(appPath("/?c=c1"));
  await expect(
    page.locator(".message-assistant .message-actions button"),
  ).toHaveCount(1);
  await expect(
    page.locator(".message-assistant .message-actions small"),
  ).toBeVisible();
});

const researchEntries = [
  {
    id: "1",
    kind: "files",
    title: "یافتن فایل‌های مرتبط",
    detail: "93 فایل برای بررسی انتخاب شد.",
    state: "complete",
    started_at: "2026-11-21T09:00:00Z",
    elapsed_ms: 2400,
    document_count: 93,
    documents: [
      {
        document_id: "manual",
        title: "راهنمای سیستم آب‌بندی",
        filename: "Seal manual.txt",
      },
    ],
  },
  {
    id: "2",
    kind: "chunks",
    title: "جست‌وجوی بخش‌های مرتبط",
    detail: "1 بخش مرتبط پیدا شد.",
    state: "complete",
    started_at: "2026-11-21T09:00:03Z",
    elapsed_ms: 1800,
    sources: [
      {
        number: 1,
        title: "راهنمای سیستم آب‌بندی",
        page: 12,
        excerpt: "Flush is supplied from reservoir V-2200.",
        chunk_id: "chunk",
      },
    ],
  },
  {
    id: "3",
    kind: "vision",
    title: "بررسی تصویر با مدل بینایی",
    detail: "The drawing labels the upper connection FLUSH IN. The return branch is shown on the opposite edge of the same drawing, below the outlet connection. The lower connection is labeled DRAIN.",
    state: "complete",
    started_at: "2026-11-21T09:00:06Z",
    elapsed_ms: 3200,
    assets: [
      {
        title: "Seal drawing",
        source: "Drawing index",
        page: 3,
        reference: "seal-figure",
      },
    ],
  },
];

test("live research progress and optional operation history", async ({
  page,
}, testInfo) => {
  await page.addInitScript(() => {
    const original = window.fetch;
    window.fetch = async (input, init) => {
      if (!String(input).endsWith("/messages")) return original(input, init);
      const encoder = new TextEncoder();
      return new Response(
        new ReadableStream({
          start(controller) {
            const send = (kind: string, data: any) =>
              controller.enqueue(
                encoder.encode(
                  `event: ${kind}\ndata: ${JSON.stringify(data)}\n\n`,
                ),
              );
            send("meta", { question_id: "q", answer_id: "a" });
            send("activity", {
              id: "1",
              kind: "files",
              title: "یافتن فایل‌های مرتبط",
              detail: "",
              state: "running",
              started_at: new Date().toISOString(),
            });
            send("status", { text: "در حال یافتن فایل‌های مرتبط…" });
            (window as any).pushResearch = (entries: any[]) => {
              for (const entry of entries) send("activity", entry);
            };
            const writing = {
              id: "answer", kind: "answer", title: "نوشتن پاسخ نهایی",
              detail: "", state: "running", started_at: new Date().toISOString(),
            };
            (window as any).beginWriting = () => {
              send("activity", writing);
              send("status", { text: "در حال نوشتن پاسخ نهایی…" });
            };
            (window as any).draftResearch = () => {
              send("token", { text: "پاسخ مستند [F:146" });
            };
            (window as any).finishResearch = (entries: any[]) => {
              (window as any).pushResearch(entries);
              send("token", { text: "96] آماده شد." });
              send("activity", { ...writing, state: "complete" });
              send("done", { id: "a" });
              controller.close();
            };
            init?.signal?.addEventListener("abort", () =>
              controller.error(new DOMException("Aborted", "AbortError")),
            );
          },
        }),
        { headers: { "Content-Type": "text/event-stream" } },
      );
    };
  });
  await page.goto(appPath("/?new=1"));
  await page
    .getByRole("textbox", { name: "پیام شما" })
    .fill("مسیر آب‌بندی را از نقشه بررسی کن");
  await page.getByRole("button", { name: "ارسال پیام", exact: true }).click();
  await expect(page.locator(".stream-status")).toContainText(
    "در حال یافتن فایل‌های مرتبط",
  );
  const spinner = page.locator(".stream-status svg.spin");
  await expect(spinner).toBeVisible();
  // Check the painted indicator even when CSS animations are suppressed.
  await page.addStyleTag({ content: ".stream-status .spin, .stream-status .spin * { animation: none !important; }" });
  const ring = spinner.locator(".spinner-ring");
  const readAngle = () => ring.evaluate((element: SVGGElement) => {
    const matrix = element.getCTM()!;
    return Math.atan2(matrix.b, matrix.a);
  });
  for (const reducedMotion of ["no-preference", "reduce"] as const) {
    await page.emulateMedia({ reducedMotion });
    await expect(ring.locator(".lucide-loader-circle")).toBeVisible();
    const initialAngle = await readAngle();
    await expect.poll(() => readAngle()).not.toBeCloseTo(initialAngle, 1);
    const ringFrame = await spinner.screenshot({ animations: "allow" });
    await expect.poll(async () => (await spinner.screenshot({ animations: "allow" })).equals(ringFrame)).toBe(false);
  }
  await page.emulateMedia({ reducedMotion: "no-preference" });
  const reply = page.locator(".message-assistant > .markdown");
  await page.evaluate((entries) => (window as any).pushResearch(entries), [
    researchEntries[0],
    researchEntries[1],
    {
      ...researchEntries[1],
      id: "live-0",
      kind: "review",
      title: "بررسی شواهد ۱",
      public_update: "در حال تطبیق 2 نقشه برای تجهیز H-1001 هستم.",
    },
    researchEntries[2],
  ]);
  const updates = page.locator(".research-progress .research-update");
  await expect(updates).toHaveCount(4);
  await expect(updates.nth(0)).toHaveText("۹۳ فایل برای بررسی انتخاب شد.");
  await expect(updates.nth(1)).toHaveText("۱ بخش مرتبط پیدا شد.");
  await expect(updates.nth(2)).toHaveText(
    "در حال تطبیق ۲ نقشه برای تجهیز H-1001 هستم.",
  );
  const findings = page.getByRole("region", { name: "یافته‌های موقت" });
  await expect(findings).toContainText("The drawing labels the upper connection FLUSH IN.");
  const liveReading = findings.locator(".research-vision");
  await expect(liveReading.locator(".research-vision-label")).toHaveText("نتیجه بررسی تصویر توسط بینایی ماشینی");
  await expect(liveReading.locator("summary")).not.toContainText("labeled DRAIN");
  await expect(liveReading.locator(".markdown")).toBeHidden();
  await liveReading.locator("summary").press("Enter");
  await expect(liveReading.locator(".markdown")).toBeVisible();
  await expect(liveReading.locator(".markdown")).toContainText("labeled DRAIN");
  await liveReading.locator("summary").press("Enter");
  await expect(liveReading.locator(".markdown")).toBeHidden();
  expect((await page.locator(".stream-status").boundingBox())!.y)
    .toBeGreaterThan((await findings.boundingBox())!.y);
  await page.screenshot({ path: testInfo.outputPath("research-progress.png") });
  const liveDetails = page.getByRole("button", { name: "مشاهده جزییات", exact: true });
  const historyButton = page.getByRole("button", { name: "روند بررسی", exact: true });
  await expect(liveDetails).toHaveCount(researchHistoryEnabled ? 1 : 0);
  await page.evaluate(() => (window as any).beginWriting());
  await expect(liveDetails).toHaveCount(0);
  await expect(historyButton).toHaveCount(researchHistoryEnabled ? 1 : 0);
  await expect(updates).toHaveCount(0);
  await expect(findings).toHaveCount(0);
  await expect(reply).toHaveCount(0);
  await page.evaluate(() => (window as any).draftResearch());
  await expect(reply).toHaveText("پاسخ مستند");
  await expect(page.locator(".stream-status")).toHaveText("در حال نوشتن پاسخ نهایی…");
  const actions = page.locator(".message-assistant .message-actions");
  const panel = page.getByRole("dialog", { name: "روند بررسی این پاسخ" });
  if (!researchHistoryEnabled) {
    await expect(actions).toHaveCount(0);
    await page.evaluate(() => (window as any).finishResearch([]));
    await expect(reply).toHaveText("پاسخ مستند آماده شد.");
    await expect(actions.getByRole("button", { name: "کپی پاسخ" })).toBeVisible();
    await expect(historyButton).toHaveCount(0);
    await expect(panel).toHaveCount(0);
    return;
  }
  await expect(actions.getByRole("button")).toHaveCount(1);
  await expect(historyButton).toHaveText("");
  await historyButton.click();
  const timelineSteps = panel.locator(".research-step");
  await expect(timelineSteps.first()).toHaveCSS("border-right-width", "0px");
  await expect(timelineSteps.first()).toHaveCSS("border-bottom-width", "1px");
  await expect(timelineSteps.last()).toHaveCSS("border-bottom-width", "0px");
  await expect(panel.getByText("در حال اجرا", { exact: true })).toHaveCount(1);
  await expect(panel.locator(".research-activity-dot")).toHaveCount(1);
  await expect(panel.getByText("۹۳ فایل برای بررسی انتخاب شد.")).toBeVisible();
  await expect(panel.getByText("۲٫۴ ثانیه")).toBeVisible();
  const timeline = panel.locator(".research-timeline");
  const steps = Array.from({ length: 16 }, (_, index) => ({
    ...researchEntries[1],
    id: `live-${index}`,
    kind: "review",
    title: `بررسی شواهد ${index + 1}`,
    detail: index === 0
      ? "3 ردیف بررسی شد؛ تعداد کل ردیف‌ها: 24."
      : researchEntries[1].detail,
    sources: [],
  }));
  const push = (entries: typeof steps) =>
    page.evaluate((entries) => (window as any).pushResearch(entries), entries);
  const distanceFromEnd = () =>
    timeline.evaluate(
      (list) => list.scrollHeight - list.clientHeight - list.scrollTop,
    );
  await push(steps.slice(0, 14));
  await expect(
    panel.getByText(steps[13].title, { exact: true }),
  ).toBeInViewport();
  await expect.poll(distanceFromEnd).toBeLessThan(2);
  await timeline.hover();
  await page.mouse.wheel(0, -2000);
  await expect.poll(() => timeline.evaluate((list) => list.scrollTop)).toBe(0);
  await push(steps.slice(14, 15));
  await expect(
    panel.getByText(steps[14].title, { exact: true }),
  ).not.toBeInViewport();
  await page.mouse.wheel(0, 4000);
  await expect.poll(distanceFromEnd).toBeLessThan(2);
  await page.evaluate(
    (entries) => (window as any).finishResearch(entries),
    [...researchEntries, steps[15]],
  );
  await expect(panel.locator(".research-step")).toHaveCount(20);
  await expect(
    panel.getByText(steps[15].title, { exact: true }),
  ).toBeInViewport();
  await expect.poll(distanceFromEnd).toBeLessThan(2);
  await expect(panel.getByText("در حال اجرا", { exact: true })).toHaveCount(0);
  await expect(panel.locator(".research-activity-dot")).toHaveCount(0);
  await expect(panel.getByText("۳ ردیف بررسی شد؛ تعداد کل ردیف‌ها: ۲۴.")).toBeVisible();
  const savedReading = panel.locator(".research-vision");
  await expect(savedReading.locator(".research-vision-label")).toHaveText("نتیجه بررسی تصویر توسط بینایی ماشینی");
  await expect(savedReading.locator("summary")).toContainText("FLUSH IN.");
  await expect(savedReading.locator(".research-detail")).toBeHidden();
  await savedReading.locator("summary").click();
  await expect(savedReading.locator(".research-detail")).toBeVisible();
  await expect(savedReading.locator(".research-detail")).toContainText("labeled DRAIN");
  await savedReading.locator("summary").click();
  await expect(savedReading.locator(".research-detail")).toBeHidden();
  await page.screenshot({ path: testInfo.outputPath("research-panel.png") });
  const figures = panel.getByText("شکل‌ها", { exact: true });
  const header = figures.locator("..");
  const arrow = header.locator(".research-disclosure");
  const count = await header.locator(".research-document-count").boundingBox();
  const arrowBox = await arrow.boundingBox();
  expect(Math.abs(count!.y + count!.height / 2 - arrowBox!.y - arrowBox!.height / 2)).toBeLessThan(1);
  expect((await arrow.boundingBox())!.x).toBeGreaterThan((await figures.boundingBox())!.x);
  await expect(arrow).toHaveCSS("transform", "none");
  await expect(panel.getByText("Seal drawing")).toBeHidden();
  await figures.click();
  await expect(arrow).toHaveCSS("transform", "matrix(0, -1, 1, 0, 0, 0)");
  await panel.getByText("Seal drawing").click();
  await expect(panel.getByRole("link", { name: "مشاهده منبع" })).toBeVisible();
  await figures.click();
  await expect(panel.getByText("Seal drawing")).toBeHidden();
  await panel.getByText("بخش‌های مرتبط", { exact: true }).click();
  const sourceButton = panel.getByRole("button", { name: /راهنمای سیستم آب‌بندی/ });
  await sourceButton.click();
  await expect(page.getByRole("dialog", { name: "قطعه متن ۱" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(panel).toBeVisible();
  await expect(sourceButton).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(panel).toHaveCount(0);
  await expect(page.locator(".message-assistant .markdown")).toHaveText(
    "پاسخ مستند آماده شد.",
  );
  await expect(page.locator(".research-progress .research-update")).toHaveCount(
    0,
  );
  await expect(actions.getByRole("button", { name: "روند بررسی", exact: true })).toHaveText("");
  await expect(actions.getByRole("button")).toHaveCount(3);
  await expect(actions.getByRole("button", { name: "کپی پاسخ" })).toBeVisible();
  await expect(
    actions.getByRole("button", { name: "تولید دوباره پاسخ" }),
  ).toBeVisible();
  await page.route("**/api/conversations/c1", (route) =>
    route.fulfill({
      json: {
        id: "c1",
        messages: [
          {
            id: "a",
            role: "assistant",
            content: "پاسخ مستند [F:14696].\n\n۱. مورد اول. ۲. مورد دوم. ۳. مورد سوم. ۴. مورد چهارم. ۵. مورد پنجم.",
            attributes: {
              research: researchEntries,
              status: "complete",
              assets: [1, 2, 3].map((number) => ({
                kind: "figure",
                reference: "figure-" + number,
                title: "نقشه " + number,
                url: "/api/assets/figure-" + number + "/image",
              })),
            },
          },
        ],
      },
    }),
  );
  await page.reload();
  await expect(reply.getByRole("listitem")).toHaveCount(5);
  await expect(reply).not.toContainText("F:14696");
  const thumbnails = page.locator(".figure-gallery .figure-thumbnail");
  await expect(thumbnails).toHaveCount(3);
  const positions = await thumbnails.evaluateAll((figures) =>
    figures.map((figure) => figure.getBoundingClientRect().top),
  );
  expect(Math.max(...positions) - Math.min(...positions)).toBeLessThan(1);
  await page.getByRole("button", { name: /روند بررسی/ }).click();
  await expect(page.locator(".research-step")).toHaveCount(3);
  await expect(page.locator(".research-panel").getByText("۹۳ فایل برای بررسی انتخاب شد.")).toBeVisible();
});

test("saved answers respect the operation history switch", async ({ page }) => {
  await page.route("**/api/conversations/c1", (route) => route.fulfill({ json: {
    id: "c1",
    messages: [{
      id: "a",
      role: "assistant",
      content: "پاسخ آماده است.",
      attributes: { status: "complete", research: researchEntries },
    }],
  } }));
  await page.goto(appPath("/?c=c1"));
  await expect(page.getByText("پاسخ آماده است.", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "کپی پاسخ" })).toBeVisible();
  await expect(page.getByRole("button", { name: "روند بررسی", exact: true }))
    .toHaveCount(researchHistoryEnabled ? 1 : 0);
  await expect(page.locator("#research-panel")).toHaveCount(0);
});

for (const width of [1440, 390]) {
  test(`research files expand in levels and align long names at ${width}px`, async ({
    page,
  }, testInfo) => {
    test.skip(!researchHistoryEnabled, "Requires NEXT_PUBLIC_RESEARCH_HISTORY=true at build time");
    await page.setViewportSize({ width, height: 950 });
    const documents = [
      {
        document_id: "short",
        title: "AE-2001: quality (9)",
        filename: "quality.md",
      },
      {
        document_id: "long",
        title: "02.6.5_Fieldbus_Control_System: control (16)",
        filename:
          "S1__control-systems__02-6-5-fieldbus-control-system__control-016__65dd517d7361.md",
      },
      {
        document_id: "persian",
        title: "راهنمای نصب و نگهداری تجهیزات",
        filename: "راهنمای تجهیزات.md",
      },
      {
        document_id: "unbroken",
        title: "A".repeat(100),
        filename: "B".repeat(180) + ".md",
      },
    ];
    await page.route("**/api/conversations/c1", (route) =>
      route.fulfill({
        json: {
          id: "c1",
          messages: [
            {
              id: "a",
              role: "assistant",
              content: "پاسخ آماده است.",
              attributes: {
                status: "complete",
                research: [
                  { ...researchEntries[0], document_count: 112, documents },
                ],
              },
            },
          ],
        },
      }),
    );
    await page.goto(appPath("/?c=c1"));
    const toggle = page.getByRole("button", { name: /روند بررسی/ });
    const chat = page.locator(".chat-scroll");
    const composer = page.locator(".composer-area");
    const expandedChat = (await chat.boundingBox())!;
    await toggle.click();
    const panel = page.getByRole("dialog", { name: "روند بررسی این پاسخ" });
    await expect(panel).not.toHaveAttribute("aria-modal", "true");
    const panelBounds = (await panel.boundingBox())!;
    const dockedChat = (await chat.boundingBox())!;
    if (width === 1440) {
      expect(panelBounds.x + panelBounds.width).toBeCloseTo(dockedChat.x, 0);
      expect(dockedChat.width).toBeLessThan(expandedChat.width);
      expect(dockedChat.x).toBeGreaterThan(expandedChat.x);
      await page.getByRole("textbox", { name: "پیام شما" }).fill("پیام آزمایشی");
      await expect(panel).toBeVisible();
    } else {
      const composerBounds = (await composer.boundingBox())!;
      expect(panelBounds.y).toBeGreaterThanOrEqual(
        composerBounds.y + composerBounds.height - 1,
      );
    }
    const group = panel.locator(".research-documents");
    const groupHeader = group.locator(":scope > summary");
    const groupArrow = groupHeader.locator(".research-disclosure");
    const groupCount = groupHeader.locator(".research-document-count");
    const iconBounds = (await groupArrow.boundingBox())!;
    const countBounds = (await groupCount.boundingBox())!;
    expect(iconBounds.x).toBeGreaterThan(countBounds.x);
    expect(Math.abs(iconBounds.y + iconBounds.height / 2 - countBounds.y - countBounds.height / 2)).toBeLessThan(1);
    await expect(group).not.toHaveAttribute("open");
    await expect(
      panel.getByText(documents[0].title, { exact: true }),
    ).toBeHidden();
    await groupHeader.focus();
    await page.keyboard.press("Enter");
    await expect(group).toHaveAttribute("open", "");
    await expect(groupArrow).toHaveCSS("transform", "matrix(0, -1, 1, 0, 0, 0)");
    await expect(
      panel.getByText(documents[0].title, { exact: true }),
    ).toBeVisible();
    await expect(
      panel.getByText(documents[0].filename, { exact: true }),
    ).toBeHidden();
    await expect(
      panel.getByText("نمایش ۴ فایل از ۱۱۲ فایل انتخاب‌شده"),
    ).toBeVisible();
    const titles = panel.locator(".research-file > summary > strong");
    const short = (await titles.nth(0).boundingBox())!;
    const long = (await titles.nth(1).boundingBox())!;
    expect(Math.abs(short.x - long.x)).toBeLessThan(1);
    expect(Math.abs(short.width - long.width)).toBeLessThan(1);
    await panel.locator(".research-file > summary").nth(1).click();
    await panel.locator(".research-file > summary").nth(3).click();
    await expect(
      panel.getByText(documents[1].filename, { exact: true }),
    ).toBeVisible();
    expect(
      await panel
        .locator(".research-timeline")
        .evaluate((el) => el.scrollWidth <= el.clientWidth),
    ).toBe(true);
    await page.screenshot({
      path: testInfo.outputPath("research-files-expanded.png"),
    });
    await group.locator(":scope > summary").click();
    await expect(
      panel.getByText(documents[1].filename, { exact: true }),
    ).toBeHidden();
    await page.keyboard.press("Escape");
    await toggle.click();
    await expect(panel.locator(".research-documents")).not.toHaveAttribute(
      "open",
    );
  });
}

test.describe("answer review lists", () => {
  for (const { viewport, minimumListHeight, theme } of [
    { viewport: { width: 1440, height: 950 }, minimumListHeight: 475, theme: "light" },
    { viewport: { width: 390, height: 844 }, minimumListHeight: 253, theme: "dark" },
  ]) {
    test(`long lists scroll independently at ${viewport.width}px`, async ({
      page,
    }, testInfo) => {
      test.skip(!researchHistoryEnabled, "Requires NEXT_PUBLIC_RESEARCH_HISTORY=true at build time");
      await page.setViewportSize(viewport);
      await page.addInitScript((theme) => localStorage.setItem("atlas-theme", theme), theme);
      const items = Array.from({ length: 24 }, (_, index) => index + 1);
      const documents = items.map((number) => ({
        document_id: `maintenance-${number}`,
        title: `دستورالعمل نگهداری دوره‌ای و بازرسی پمپ گردش آب شماره ${number}`,
        filename: `pump-maintenance-${number}.pdf`,
      }));
      const sources = items.map((number) => ({
        ...researchEntries[1].sources![0],
        number,
        chunk_id: `inspection-${number}`,
        title: `بازرسی دوره‌ای پمپ ${number}`,
      }));
      const assets = items.map((number) => ({
        ...researchEntries[2].assets![0],
        title: `نقشه لوله‌کشی پمپ ${number}`,
        reference: `pump-drawing-${number}`,
      }));
      await page.route("**/api/conversations/c1", (route) =>
        route.fulfill({
          json: {
            id: "c1",
            messages: [{
              id: "a",
              role: "assistant",
              content: "پاسخ آماده است.",
              attributes: {
                status: "complete",
                research: [
                  researchEntries[0],
                  { ...researchEntries[0], id: "maintenance", documents },
                  { ...researchEntries[1], sources },
                  { ...researchEntries[2], assets },
                ],
              },
            }],
          },
        }),
      );
      await page.goto(appPath("/?c=c1"));
      await page.getByRole("button", { name: /روند بررسی/ }).click();
      const panel = page.getByRole("dialog", { name: "روند بررسی این پاسخ" });
      const groups = panel.locator(".research-documents");
      await expect(groups).toHaveCount(4);
      const [shortGroup, ...longGroups] = await groups.all();
      await shortGroup.locator(":scope > summary").click();
      expect(await shortGroup.locator(".research-document-list").evaluate(
        (list) => list.scrollHeight - list.clientHeight,
      )).toBe(0);

      for (const [index, group] of longGroups.entries()) {
        const header = group.locator(":scope > summary");
        await header.click();
        const list = group.locator(".research-document-list");
        const lastItem = list.locator(":scope > :is(details, button)").last();
        await expect(group).toHaveCSS("border-width", "1px");
        await expect(list).toHaveCSS("border-width", "0px");
        const headerBounds = (await header.boundingBox())!;
        const listBounds = (await list.boundingBox())!;
        expect(listBounds.y).toBeCloseTo(headerBounds.y + headerBounds.height, 0);
        expect(listBounds.width).toBeCloseTo(headerBounds.width, 0);
        expect(await lastItem.evaluate((item) => item.parentElement!.clientWidth - item.getBoundingClientRect().width))
          .toBeLessThanOrEqual(9);
        expect(await list.evaluate((element) => element.clientHeight))
          .toBeGreaterThanOrEqual(minimumListHeight);
        expect(await list.evaluate((element) => element.scrollHeight - element.clientHeight))
          .toBeGreaterThan(0);
        expect(await list.evaluate((element) => element.scrollWidth - element.clientWidth))
          .toBe(0);
        const firstControl = list.locator(":scope > details > summary, :scope > button").first();
        await header.press("Tab");
        await expect(firstControl).toBeFocused();
        await expect(firstControl).toHaveCSS("outline-offset", "-2px");
        await expect(lastItem).not.toBeInViewport();
        await list.hover();
        await page.mouse.wheel(0, 2000);
        await expect.poll(() => list.evaluate((element) => element.scrollTop))
          .toBeGreaterThan(0);
        await expect(lastItem).toBeInViewport();
        await expect(header).toBeInViewport();
        await panel.screenshot({ path: testInfo.outputPath(`scrolled-list-${index + 1}.png`) });
        await header.click();
      }
    });
  }
});

test("mobile operation history fits the screen and restores focus", async ({
  page,
}, testInfo) => {
  test.skip(!researchHistoryEnabled, "Requires NEXT_PUBLIC_RESEARCH_HISTORY=true at build time");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript(() =>
    localStorage.setItem("atlas-theme", "dark"),
  );
  await page.route("**/api/conversations/c1", (route) =>
    route.fulfill({
      json: {
        id: "c1",
        messages: [
          {
            id: "a",
            role: "assistant",
            content: "",
            attributes: { status: "stopped", research: researchEntries },
          },
        ],
      },
    }),
  );
  await page.goto(appPath("/?c=c1"));
  const toggle = page.getByRole("button", { name: /روند بررسی/ });
  await toggle.click();
  const panel = page.getByRole("dialog", { name: "روند بررسی این پاسخ" });
  await panel.screenshot({
    path: testInfo.outputPath("research-panel-dark.png"),
  });
  const bounds = await panel.boundingBox();
  expect(bounds!.x).toBeGreaterThanOrEqual(0);
  expect(bounds!.width).toBeLessThanOrEqual(390);
  await page.keyboard.press("Escape");
  await expect(toggle).toBeFocused();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth > innerWidth,
    ),
  ).toBe(false);
});

for (const theme of ["light", "dark"]) {
  for (const width of [1440, 390]) {
    test(`chat composer and custom logo on ${theme} at ${width}px`, async ({
      page,
    }, testInfo) => {
      await page.setViewportSize({ width, height: 950 });
      await page.addInitScript(
        (theme) => localStorage.setItem("atlas-theme", theme),
        theme,
      );
      await page.route("**/api/public/branding", (route) =>
        route.fulfill({
          json: {
            name: "اطلس",
            tagline: "دستیار دانش سازمانی",
            logo_url: appPath("/api/public/logo?v=logo.png"),
          },
        }),
      );
      await page.route("**/api/public/logo?*", (route) =>
        route.fulfill({
          contentType: "image/svg+xml",
          body: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><path fill="#18335f" d="M8 8h48v12H26L56 44v12H8V44h30L8 20z"/></svg>',
        }),
      );
      await page.goto(appPath("/"));
      const symbol = page.locator(".welcome-mark .brand-symbol-custom");
      const logo = symbol.locator("img");
      await expect(logo).toBeVisible();
      const sidebarSymbol = page.locator(".sidebar-top .brand-symbol-custom");
      await expect(sidebarSymbol).toHaveCSS("background-color", "rgba(223, 237, 255, 0.58)");
      await expect(sidebarSymbol).toHaveCSS("opacity", "1");
      await expect(sidebarSymbol).toHaveCSS("border-top-width", "1px");
      await expect(sidebarSymbol).toHaveCSS("border-radius", "12px");
      await expect(sidebarSymbol).toHaveCSS("backdrop-filter", "blur(12px)");
      await expect(sidebarSymbol.locator("img")).toHaveCSS("filter", "none");
      await expect(sidebarSymbol.locator("img")).toHaveCSS("opacity", "1");
      await expect(symbol).toHaveCSS("background-image", "none");
      await expect(symbol).toHaveCSS("border-top-width", "0px");
      await expect(symbol).toHaveCSS("box-shadow", "none");
      await expect(page.locator(".welcome h1")).toHaveText(
        "از دانش سازمانی بپرسید",
      );
      await expect(page.locator(".welcome > p")).toHaveText(
        "از منابع شرکت پاسخ زنده و گزارش مستند بگیرید.",
      );
      await expect
        .poll(() =>
          logo.evaluate((image) => (image as HTMLImageElement).naturalWidth),
        )
        .toBeGreaterThan(0);
      await expect(page.getByRole("combobox", { name: "حالت پاسخ‌گویی" })).toHaveCount(0);
      await page.screenshot({
        path: testInfo.outputPath("chat-composer-logo.png"),
      });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth > innerWidth,
        ),
      ).toBe(false);
    });
  }
}
