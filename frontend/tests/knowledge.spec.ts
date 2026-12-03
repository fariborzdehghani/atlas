import { appPath, basePath } from "./paths";
import { test, expect } from "@playwright/test";
import { mkdtemp, mkdir, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";

test.beforeEach(async ({ page }) => {
  const libraries: any[] = [
    {
      id: "kb1",
      name: "دانش مهندسی",
      description: "مستندات فنی",
      groups: [],
      private: false,
      count: 0,
    },
  ];
  let settings = {
    chunk_size: 800,
    chunk_overlap: 80,
    min_chunk_size: 50,
    top_k: 12,
    candidate_k: 48,
    context_chars: 40000,
    hybrid: true,
    rerank: false,
    modules: { router: true, tables: true, figures: true },
    providers: [],
    routing_provider_id: "",
    system_prompt: "",
    bundle_path: "",
    qdrant_url: "",
    qdrant_api_key: "",
  };
  const folders = ["پمپ‌ها", "پمپ‌ها/راهنماها"];
  await page.route("**/api/**", async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      endpoint = url.pathname.slice(basePath.length);
    let value: any = [];
    if (endpoint === "/api/auth/me")
      value = {
        user: {
          id: "u1",
          name: "مدیر دانش",
          role: "admin",
          email: "admin@example.test",
          groups: [],
        },
        csrf: "csrf",
      };
    else if (endpoint === "/api/public/branding")
      value = {
        name: "پایگاه دانش",
        tagline: "دستیار دانش سازمانی",
        logo_url: "",
      };
    else if (endpoint === "/api/admin/settings") {
      if (request.method() === "PUT") settings = request.postDataJSON();
      value = settings;
    } else if (endpoint === "/api/models")
      value = { models: [], default: "", modules: {} };
    else if (endpoint === "/api/knowledge") {
      if (request.method() === "POST") {
        const row = {
          ...request.postDataJSON(),
          id: "kb2",
          count: 0,
          private: false,
        };
        libraries.push(row);
        value = row;
      } else value = libraries;
    } else if (endpoint === "/api/knowledge/kb1") {
      Object.assign(libraries[0], request.postDataJSON());
      value = { ok: true };
    } else if (endpoint.endsWith("/folders")) {
      if (request.method() === "POST") {
        folders.push(request.postDataJSON().path);
        value = { ok: true };
      } else value = folders;
    } else if (endpoint === "/api/admin/overview")
      value = {
        users: 1,
        documents: 0,
        conversations: 0,
        queued: 0,
        audit: [],
        disk_free_gb: 3,
      };
    else if (endpoint.endsWith("/syncs"))
      value = { root: "/opt/atlas/data/sync", sources: [] };
    else if (/\/api\/knowledge\/[^/]+\/documents$/.test(endpoint))
      value = { items: [], total: 0 };
    else if (endpoint === "/api/documents" && request.method() === "POST")
      value = { id: "d1", sync_status: "created" };
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(value),
    });
  });
});

test("bundle import shows server progress and resumes tracking after reload", async ({ page }) => {
  let posts = 0;
  let complete = false;
  await page.route("**/api/admin/bundle/import", (route) => {
    const posting = route.request().method() === "POST";
    if (posting) {
      expect(route.request().postDataJSON()).toEqual({ kb_id: "kb1" });
      posts++;
    }
    const status = posting ? { status: "queued" } : complete
      ? { status: "complete", count: 11919 }
      : { status: "running", checked: 11750, total: 11919 };
    return route.fulfill({
      status: posting ? 202 : 200,
      json: posts ? { id: "import-1", kb_id: "kb1", ...status } : null,
    });
  });
  await page.goto(appPath("/knowledge/import/"));
  await page.getByRole("combobox", { name: "پایگاه مقصد" }).click();
  await page.getByRole("option", { name: "دانش مهندسی" }).click();
  const submit = page.getByRole("button", { name: "ورود فهرست اسناد" });
  await submit.click();
  const progress = page.getByRole("progressbar", { name: "پیشرفت ورود بسته" });
  await expect(progress).toHaveAttribute("value", "11750");
  await page.reload();
  await expect(progress).toHaveAttribute("max", "11919");
  await expect(submit).toBeDisabled();
  complete = true;
  await expect(page.getByRole("status")).toContainText("سند وارد شد");
  await expect(page.getByRole("status").getByRole("link")).toHaveAttribute("href", appPath("/knowledge/?kb=kb1"));
  expect(posts).toBe(1);
});

test("files load only after selection and search uses paged server results", async ({
  page,
}) => {
  const requests: URL[] = [];
  await page.route("**/api/knowledge/kb1/documents?**", (route) => {
    const url = new URL(route.request().url());
    requests.push(url);
    const offset = Number(url.searchParams.get("offset"));
    const search = url.searchParams.get("search");
    const total = search ? 1 : 105;
    const items = Array.from(
      { length: search ? 1 : Math.min(50, total - offset) },
      (_, i) => ({
        id: String(offset + i),
        kb_id: "kb1",
        title: search ? "Matched document" : `Manual ${offset + i}`,
        equipment: [],
        status: "ready",
        created_at: "2026-11-01T10:00:00Z",
      }),
    );
    return route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({ items, total }),
    });
  });
  await page.goto(appPath("/knowledge/"));
  await expect(page.locator(".kb-card")).toBeVisible();
  expect(requests).toHaveLength(0);
  await expect(page.locator("tbody tr")).toHaveCount(0);
  await page.locator(".kb-card").click();
  await expect(page.locator("tbody tr")).toHaveCount(50);
  await page.getByRole("button", { name: "بعدی", exact: true }).click();
  await expect(page.getByText("Manual 50", { exact: true })).toBeVisible();
  expect(requests.at(-1)?.searchParams.get("offset")).toBe("50");
  await page.getByPlaceholder("جست‌وجوی سند یا تجهیز").fill("Matched");
  await expect(page.locator("tbody tr")).toHaveCount(1);
  expect(requests.at(-1)?.searchParams.get("offset")).toBe("0");
  await page
    .getByRole("button", { name: "بازگشت به پایگاه‌ها", exact: true })
    .click();
  await expect(page.locator("tbody tr")).toHaveCount(0);
});

test("indexed Knowledge has no local download or reindex action", async ({
  page,
}) => {
  await page.route("**/api/documents/qdrant-source", async (route) => {
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        id: "qdrant-source",
        kb_id: "kb1",
        title: "راهنمای تجهیز",
        kind: "document",
        site: "S1",
        equipment: [],
        folder_path: "",
        status: "ready",
        error: "",
        chunk_count: 0,
        content: "",
        catalog_only: true,
        created_at: "2026-11-16T00:00:00Z",
      }),
    });
  });
  await page.goto(appPath("/knowledge/document/?id=qdrant-source"));
  await expect(page.getByText("دانش نمایه‌شده")).toBeVisible();
  await expect(
    page.getByText(/متن این منبع از پایگاه برداری بازیابی می‌شود/),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "دریافت فایل اصلی" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "پردازش دوباره" }),
  ).toBeDisabled();
});

test("settings opens administration and sidebar stays navy in either theme", async ({
  page,
}) => {
  await page.goto(appPath("/"));
  const settings = page
    .getByRole("navigation", { name: "منوی اصلی" })
    .getByRole("link", { name: "تنظیمات", exact: true });
  await expect(settings).toBeVisible();
  const theme = await page.locator("html").getAttribute("data-theme");
  await settings.click();
  await expect(page).toHaveURL(/\/admin\//);
  await expect(page.locator("html")).toHaveAttribute(
    "data-theme",
    theme || "light",
  );
  await expect(page.locator(".sidebar")).toHaveCSS(
    "background-color",
    "rgb(16, 43, 77)",
  );
  const themeToggle = page.getByRole("button", { name: "فعال کردن حالت تیره" });
  const themeBounds = (await themeToggle.boundingBox())!;
  const navBounds = (await page.locator(".admin-tabs").boundingBox())!;
  expect(themeBounds.x + themeBounds.width).toBeLessThanOrEqual(navBounds.x);
  expect(themeBounds.y).toBeGreaterThanOrEqual(navBounds.y);
  await themeToggle.click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator(".sidebar")).toHaveCSS(
    "background-color",
    "rgb(16, 43, 77)",
  );
});

test("administration links to automatically registered Knowledge", async ({
  page,
}) => {
  await page.route("**/api/admin/overview", async (route) => {
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        users: 1,
        documents: 10,
        conversations: 0,
        queued: 0,
        audit: [],
        disk_free_gb: 3,
        v5_registration: {
          enabled: true,
          status: "ready",
          library_id: "automatic-v5",
          library_name: "Technical V5",
        },
      }),
    });
  });
  await page.goto(appPath("/admin/"));
  await expect(
    page.getByRole("link", { name: "Technical V5 آماده است" }),
  ).toHaveAttribute("href", appPath("/knowledge/folder/?id=automatic-v5"));
});

test("knowledge management shares the fixed settings navigation", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 550 });
  await page.goto(appPath("/admin/modules/"));
  const nav = page.getByRole("navigation", { name: "تنظیمات سامانه" });
  const header = page.locator(".settings-header");
  const scroller = page.locator(".settings-layout > .content-scroll");
  await expect(page).toHaveURL(appPath("/admin/connections/#retrieval-settings"));
  await expect(nav.getByRole("link", { name: "اتصال مدل‌ها و مسیریابی" })).toHaveClass("active");
  await expect(nav.getByRole("link", { name: "گفت‌وگوهای کاربران" })).toHaveCount(0);
  await expect(header.getByText("مدیریت سامانه", { exact: true })).toHaveCount(0);
  await expect(scroller.getByRole("heading", { name: "مدل‌های متصل" })).toBeVisible();
  await expect(scroller.getByRole("heading", { name: "تنظیمات سراسری بازیابی و پاسخ" })).toBeVisible();
  await expect(scroller.getByText("مسیریاب هوشمند", { exact: true })).toHaveCount(0);
  await expect(scroller.locator("form")).toBeVisible();
  const top = (await nav.boundingBox())!.y;
  expect(top - (await header.boundingBox())!.y).toBeLessThan(16);
  await scroller.evaluate((element) => {
    element.scrollTop = 300;
  });
  expect(
    await scroller.evaluate((element) => element.scrollTop),
  ).toBeGreaterThan(0);
  expect((await nav.boundingBox())!.y).toBe(top);
  await scroller.getByLabel("راهنمای پاسخ‌گویی").fill("پاسخ را به منابع مرتبط ارجاع دهید.");
  const saved = page.waitForRequest((request) =>
    request.method() === "PUT" && new URL(request.url()).pathname === appPath("/api/admin/settings"),
  );
  await scroller.getByRole("button", { name: "ذخیره تنظیمات" }).click();
  expect((await saved).postDataJSON().modules).toEqual({ router: true, tables: true, figures: true });
  const knowledge = nav.getByRole("link", { name: "پایگاه‌های دانش" });
  await knowledge.click();
  await expect(page).toHaveURL(/\/knowledge\//);
  await expect(knowledge).toHaveClass("active");
  await expect(page.getByRole("link", { name: "ورود بسته استخراج" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "پایگاه جدید" })).toBeVisible();
});

test("model settings keep independent agent engines and blank generation defaults", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 670 });
  const qwenGeneration = { temperature: 0.4, top_p: 0.85, max_output_tokens: 6000, enable_thinking: false };
  const connection = { kind: "chat", base_url: "https://model.example.test/v1", enabled: true };
  let settings = {
    modules: { router: true, tables: true, figures: true },
    providers: [
      { ...connection, id: "gemma", name: "Gemma", model: "gemma", agent_engine: "custom" },
      { ...connection, id: "qwen", name: "Qwen", model: "qwen", agent_engine: "custom", generation: qwenGeneration },
    ],
    default_chat_id: "gemma",
  };
  await page.route("**/api/admin/settings", (route) => {
    if (route.request().method() === "PUT") settings = route.request().postDataJSON();
    return route.fulfill({ json: settings });
  });
  await page.goto(appPath("/admin/connections/edit/?id=gemma"));
  const engine = page.getByRole("combobox", { name: "روش اجرای ایجنت" });
  const temperature = page.getByRole("spinbutton", { name: /Temperature/ });
  const topP = page.getByRole("spinbutton", { name: "Top P" });
  const tokens = page.getByRole("spinbutton", { name: "سقف توکن پاسخ نهایی" });
  await expect(engine).toHaveText("جریان اختصاصی اطلس");
  await expect(temperature).toHaveValue("");
  await expect(topP).toHaveValue("");
  await expect(tokens).toHaveValue("");
  await engine.press("Space");
  await expect(page.getByRole("option")).toHaveCount(2);
  await page.getByRole("option", { name: "فراخوانی بومی ابزارها" }).click();
  const save = page.getByRole("button", { name: "ذخیره اتصال" });
  await save.click();
  await expect(page).toHaveURL(appPath("/admin/connections/"));
  expect(settings.providers.find((provider) => provider.id === "gemma")).not.toHaveProperty("generation");
  await page.goto(appPath("/admin/connections/edit/?id=gemma"));
  await expect(engine).toHaveText("فراخوانی بومی ابزارها");
  await expect(temperature).toHaveValue("");
  await page.setViewportSize({ width: 1440, height: 950 });
  await page.goto(appPath("/admin/connections/edit/?id=qwen"));
  await expect(engine).toHaveText("جریان اختصاصی اطلس");
  await expect(temperature).toHaveValue("0.4");
  await expect(topP).toHaveValue("0.85");
  await expect(tokens).toHaveValue("6000");
  expect(settings.providers.find((provider) => provider.id === "qwen")).toHaveProperty("generation", qwenGeneration);

  await page.goto(appPath("/admin/connections/edit/"));
  await expect(engine).toHaveText("جریان اختصاصی اطلس");
  await expect(temperature).toHaveValue("");
  await expect(topP).toHaveValue("");
  await expect(tokens).toHaveValue("");
  await expect(page.getByRole("combobox", { name: "حالت تفکر" })).toHaveText("پیش‌فرض سرویس");
  await page.getByLabel("نام نمایشی").fill("New model");
  await page.getByLabel("نشانی پایه API").fill("https://model.example.test/v1");
  await page.getByLabel("شناسه مدل").fill("new-model");
  await save.click();
  await expect(page).toHaveURL(appPath("/admin/connections/"));
  const newModel = settings.providers.find((provider) => provider.model === "new-model");
  expect(newModel).toBeDefined();
  expect(newModel).not.toHaveProperty("generation");
  await page.goto(appPath("/admin/modules/"));
  await expect(page.getByRole("button", { name: "ذخیره تنظیمات" })).toBeVisible();
  await expect(engine).toHaveCount(0);
});

test("upload reports byte progress across files and retries only failures", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript(() => {
    const pending: any[] = [];
    (window as any).__uploads = pending;
    class UploadXHR {
      upload: any = {};
      status = 0;
      responseText = "";
      onload: any;
      headers: Record<string, string> = {};
      open() {}
      setRequestHeader(name: string, value: string) {
        this.headers[name] = value;
      }
      send(body: FormData) {
        const file = body.get("file") as File;
        pending.push({
          file: file.name,
          headers: this.headers,
          progress: (fraction: number) =>
            this.upload.onprogress(
              new ProgressEvent("progress", {
                lengthComputable: true,
                total: file.size,
                loaded: Math.floor(file.size * fraction),
              }),
            ),
          finish: (status = 200) => {
            this.status = status;
            this.responseText = JSON.stringify(
              status === 200
                ? { id: "d" + pending.length, sync_status: "created" }
                : { detail: "حجم فایل بیشتر از حد مجاز است." },
            );
            this.onload();
          },
        });
      }
    }
    (window as any).XMLHttpRequest = UploadXHR;
  });
  await page.goto(appPath("/knowledge/upload/?kb=kb1"));
  await page.locator('input[type="file"]').setInputFiles([
    {
      name: "بازرسی.txt",
      mimeType: "text/plain",
      buffer: Buffer.alloc(1000, 65),
    },
    {
      name: "نگهداری.txt",
      mimeType: "text/plain",
      buffer: Buffer.alloc(3000, 66),
    },
  ]);
  await page
    .getByRole("button", { name: "بارگذاری فایل‌ها", exact: true })
    .click();
  await expect
    .poll(() => page.evaluate(() => (window as any).__uploads.length))
    .toBe(1);
  await page.evaluate(() => (window as any).__uploads[0].progress(0.5));
  const bar = page.getByRole("progressbar", {
    name: "پیشرفت انتقال فایل‌ها",
    exact: true,
  });
  await expect(bar).toHaveAttribute("max", "4000");
  await expect(bar).toHaveAttribute("value", "500");
  await expect(
    page.getByRole("combobox", { name: "پایگاه دانش", exact: true }),
  ).toBeDisabled();
  await page.evaluate(() => (window as any).__uploads[0].finish());
  await expect
    .poll(() => page.evaluate(() => (window as any).__uploads.length))
    .toBe(2);
  await page.evaluate(() => (window as any).__uploads[1].progress(0.5));
  await expect(bar).toHaveAttribute("value", "2500");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({
    path: "../.work/upload-progress-mobile.png",
    animations: "disabled",
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.evaluate(() => (window as any).__uploads[1].finish(413));
  await expect(bar).toHaveAttribute("value", "1000");
  await page
    .getByRole("button", {
      name: "تلاش دوباره برای فایل‌های ناموفق",
      exact: true,
    })
    .click();
  await expect
    .poll(() => page.evaluate(() => (window as any).__uploads.length))
    .toBe(3);
  expect(await page.evaluate(() => (window as any).__uploads[2].file)).toBe(
    "نگهداری.txt",
  );
  expect(
    await page.evaluate(
      () => (window as any).__uploads[2].headers["X-CSRF-Token"],
    ),
  ).toBe("csrf");
  await page.evaluate(() => (window as any).__uploads[2].finish());
  await expect(page).toHaveURL(/\/knowledge\/\?kb=kb1/);
});

test("library preparation progress distinguishes ready, queued and failed documents", async ({
  page,
}) => {
  let statuses = ["ready", "queued", "failed"];
  await page.route("**/api/knowledge", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: JSON.stringify([
        {
          id: "kb1",
          name: "V5",
          groups: [],
          count: 3,
          status_counts: Object.fromEntries(
            statuses.map((s) => [s, statuses.filter((x) => x === s).length]),
          ),
        },
      ]),
    }),
  );
  await page.clock.install();
  await page.goto(appPath("/knowledge/?kb=kb1"));
  const panel = page.locator(".knowledge-processing.panel");
  await expect(panel.getByRole("progressbar")).toHaveAttribute("value", "1");
  await expect(panel.getByRole("progressbar")).toHaveAttribute("max", "3");
  await expect(panel).toContainText("۱ ناموفق");
  statuses = ["ready", "ready", "ready"];
  await page.clock.fastForward(8000);
  await expect(panel.getByRole("progressbar")).toHaveAttribute("value", "3");
  await expect(panel).toContainText("پایگاه دانش آماده است");
});

test("knowledge forms use application-wide retrieval settings", async ({
  page,
}, testInfo) => {
  await page.goto(appPath("/knowledge/?kb=kb1"));
  await page.getByRole("button", { name: "پمپ‌ها", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "راهنماها", exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "پوشه جدید", exact: true }).click();
  await page
    .getByRole("textbox", { name: "نام پوشه", exact: true })
    .fill("بازرسی");
  await page.getByRole("button", { name: "ذخیره پوشه", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "بازرسی", exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "تنظیمات پایگاه", exact: true }).click();
  await expect(
    page.getByRole("spinbutton", { name: "اندازه بخش", exact: true }),
  ).toHaveCount(0);
  const kbRequest = page.waitForRequest(
    (r) => r.method() === "PUT" && r.url().endsWith("/api/knowledge/kb1"),
  );
  await page
    .getByRole("button", { name: "ذخیره تغییرات", exact: true })
    .click();
  expect((await kbRequest).postDataJSON()).not.toHaveProperty(
    "retrieval_settings",
  );
  await page.goto(appPath("/knowledge/new/"));
  await expect(
    page.getByRole("spinbutton", { name: "اندازه بخش", exact: true }),
  ).toHaveCount(0);
  await page
    .getByRole("link", { name: "تنظیمات سراسری بازیابی", exact: true })
    .click();
  await expect(page).toHaveURL(appPath("/admin/connections/#retrieval-settings"));
  await page
    .getByRole("spinbutton", { name: "اندازه بخش", exact: true })
    .fill("400");
  await page
    .getByRole("spinbutton", { name: "تعداد منابع نهایی (Top K)", exact: true })
    .fill("6");
  const request = page.waitForRequest(
    (r) => r.method() === "PUT" && r.url().endsWith("/api/admin/settings"),
  );
  await page
    .getByRole("button", { name: "ذخیره تنظیمات", exact: true })
    .click();
  expect((await request).postDataJSON()).toMatchObject({
    chunk_size: 400,
    top_k: 6,
  });
  await page.reload();
  await expect(
    page.getByRole("spinbutton", { name: "اندازه بخش", exact: true }),
  ).toHaveValue("400");
  await expect(
    page.getByRole("spinbutton", {
      name: "تعداد منابع نهایی (Top K)",
      exact: true,
    }),
  ).toHaveValue("6");
  for (const [name, width, height] of [
    ["desktop", 1440, 950],
    ["mobile", 390, 844],
  ] as const) {
    await page.setViewportSize({ width, height });
    await expect(
      page.getByRole("spinbutton", { name: "اندازه بخش", exact: true }),
    ).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
    await page
      .getByRole("spinbutton", { name: "اندازه بخش", exact: true })
      .scrollIntoViewIfNeeded();
    await page.screenshot({
      path: testInfo.outputPath(`global-settings-${name}.png`),
      fullPage: true,
      animations: "disabled",
    });
  }
});

test("directory upload sends nested paths and sync flag", async ({ page }) => {
  const temporary = await mkdtemp(path.join(tmpdir(), "rag-browser-"));
  try {
    const directory = path.join(temporary, "مهندسی");
    const nested = path.join(directory, "پمپ‌ها");
    await mkdir(nested, { recursive: true });
    const filenames = ["راهنما.txt", "روش اجرا.DOC", "دستورالعمل.docx"];
    for (const name of filenames) await writeFile(path.join(nested, name), "test");
    await page.goto(
      appPath("/knowledge/upload/?kb=kb1&folder=پمپ‌ها&mode=sync"),
    );
    await page.locator('input[type="file"]').setInputFiles(directory);
    await expect(
      page.getByText("۳ فایل انتخاب شده", { exact: true }),
    ).toBeVisible();
    for (const name of filenames) {
      await expect(page.getByText(`مهندسی/پمپ‌ها/${name}`, { exact: true })).toBeVisible();
    }
    const bodies: string[] = [];
    page.on("request", (r) => {
      if (r.method() === "POST" && r.url().endsWith("/api/documents")) {
        bodies.push(r.postDataBuffer()!.toString("utf8"));
      }
    });
    await page
      .getByRole("button", { name: "شروع همگام‌سازی", exact: true })
      .click();
    await expect(page).toHaveURL(/\/knowledge\/\?kb=kb1/);
    expect(bodies).toHaveLength(filenames.length);
    for (const body of bodies) {
      expect(body).toContain('name="folder_path"\r\n\r\nپمپ‌ها/مهندسی/پمپ‌ها');
      expect(body).toContain('name="sync"\r\n\r\ntrue');
    }
  } finally {
    await rm(temporary, { recursive: true, force: true });
  }
});

test("login form uses a narrower desktop column and mobile fits", async ({
  page,
}) => {
  await page.route("**/api/public/branding", (route) =>
    route.fulfill({ json: { name: "اطلس", tagline: "", logo_url: "" } }),
  );
  await page.route("**/api/auth/me", (route) =>
    route.fulfill({
      status: 401,
      contentType: "application/json",
      body: '{"detail":"unauthorized"}',
    }),
  );
  await page.goto(appPath("/login/"));
  const form = await page.locator(".login-form-side").boundingBox();
  expect(form!.width).toBeLessThan(480);
  const logo = page.locator(".login-brand .brand-symbol");
  const brandName = page.locator(".login-brand-name");
  await expect(logo).toBeVisible();
  await expect(brandName).toHaveText("دستیار دانش سازمانی اطلس");
  const logoBox = (await logo.boundingBox())!;
  const nameBox = (await brandName.boundingBox())!;
  expect(logoBox.width).toBeGreaterThan(100);
  expect(logoBox.x + logoBox.width / 2).toBeCloseTo(form!.x + form!.width / 2, 0);
  expect(nameBox.x + nameBox.width / 2).toBeCloseTo(form!.x + form!.width / 2, 0);
  expect(nameBox.y).toBeGreaterThanOrEqual(logoBox.y + logoBox.height);
  const formHeading = page.getByRole("heading", { name: "ورود به سیستم" });
  await expect(formHeading).toHaveCSS("font-size", "20px");
  const photo = page.getByRole("region", { name: "معرفی سامانه" });
  const title = photo.getByRole("heading", { name: "اطلس", exact: true });
  const caption = photo.getByText("دستیار دانش سازمانی", {
    exact: true,
  });
  await expect(title).toBeVisible();
  await expect(caption).toBeVisible();
  expect((await title.boundingBox())!.y).toBeLessThan(
    (await caption.boundingBox())!.y,
  );
  const tags = photo.getByRole("list", { name: "امکانات اطلس" });
  await expect(tags.getByRole("listitem")).toHaveText([
    "منابع دانش",
    "پاسخ زنده",
    "گزارش مستند",
  ]);
  const firstTag = tags.getByRole("listitem").first();
  await expect(firstTag).toHaveCSS("background-color", /rgba\(/);
  const tagColors = await firstTag.evaluate((tag) => [
    getComputedStyle(tag).borderTopColor,
    getComputedStyle(tag.querySelector("svg")!).color,
  ]);
  expect(tagColors[0]).toBe(tagColors[1]);
  expect((await tags.boundingBox())!.y).toBeGreaterThan(
    (await caption.boundingBox())!.y,
  );
  await page.screenshot({ path: "../.work/login-narrow-desktop.png" });
  const artwork = photo.locator("img");
  await expect
    .poll(() => artwork.evaluate((image: HTMLImageElement) => image.naturalWidth))
    .toBeGreaterThan(0);
  for (const viewport of [
    { width: 1440, height: 950 },
    { width: 594, height: 623 },
    { width: 700, height: 844 },
    { width: 390, height: 844 },
  ]) {
    await page.setViewportSize(viewport);
    if (viewport.height > 700) await expect(caption).toBeVisible();
    await expect(tags).toBeInViewport();
    const framing = await artwork.evaluate((image: HTMLImageElement) => {
      const bounds = image.getBoundingClientRect();
      const frame = image.parentElement!.getBoundingClientRect();
      return {
        landscape: image.naturalWidth > image.naturalHeight,
        sameSize: bounds.width === frame.width && bounds.height === frame.height,
        fit: getComputedStyle(image).objectFit,
      };
    });
    expect(framing).toEqual({ landscape: true, sameSize: true, fit: "cover" });
    expect(await brandName.evaluate((name) =>
      name.getBoundingClientRect().height <= parseFloat(getComputedStyle(name).lineHeight) + 1,
    )).toBe(true);
    const nameBottom = (await brandName.boundingBox())!;
    const headingTop = (await formHeading.boundingBox())!.y;
    expect(headingTop - nameBottom.y - nameBottom.height).toBeGreaterThanOrEqual(23);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    ).toBe(true);
  }
});

test("knowledge explorer and sync forms fit a mobile screen", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(appPath("/knowledge/?kb=kb1&folder=پمپ‌ها"));
  await page
    .getByRole("button", { name: "راهنماها", exact: true })
    .waitFor();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({ path: "../.work/knowledge-mobile.png" });
  await page.getByRole("link", { name: "همگام‌سازی", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "همگام‌سازی پوشه", exact: true }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});
