import { appPath, basePath } from "./paths";
import { test, expect } from "@playwright/test";

test("loading uses the configured logo on refresh without flashing the default", async ({
  page,
}) => {
  let releaseBranding!: () => void;
  let brandingReady = new Promise<void>((resolve) => {
    releaseBranding = resolve;
  });
  let releaseAuth!: () => void;
  const authReady = new Promise<void>((resolve) => {
    releaseAuth = resolve;
  });
  const branding = {
    name: "نشان سازمان",
    tagline: "",
    logo_url: basePath + "/api/public/logo?v=custom",
  };
  await page.route("**/api/auth/me", async (route) => {
    await authReady;
    await route.fulfill({ status: 401, json: {} });
  });
  await page.route("**/api/public/branding", async (route) => {
    await brandingReady;
    await route.fulfill({ json: branding });
  });
  await page.route("**/api/public/logo?*", (route) =>
    route.fulfill({
      contentType: "image/svg+xml",
      body: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10" fill="blue"/></svg>',
    }),
  );

  await page.goto(appPath("/"));
  const loading = page.locator(".initial-load");
  await expect(loading).toBeVisible();
  await expect(loading.locator(".brand-symbol-default")).toHaveCount(0);
  releaseBranding();
  await expect(loading.getByRole("img", { name: branding.name })).toBeVisible();

  brandingReady = new Promise<void>((resolve) => {
    releaseBranding = resolve;
  });
  await page.reload();
  await expect(loading.getByRole("img", { name: branding.name })).toBeVisible();
  await expect(loading.locator(".brand-symbol-default")).toHaveCount(0);
  releaseBranding();
  releaseAuth();
});

test("login waits for application initialization before accepting input", async ({
  page,
}) => {
  let release!: () => void;
  const ready = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/auth/me", async (route) => {
    await ready;
    await route.fulfill({
      status: 401,
      contentType: "application/json",
      body: '{"detail":"unauthorized"}',
    });
  });
  await page.goto(appPath("/login/"));
  await expect(
    page.getByRole("button", { name: "ورود", exact: true }),
  ).toBeDisabled();
  await expect(page.locator('input[autocomplete="username"]')).toBeDisabled();
  release();
  await expect(
    page.getByRole("button", { name: "ورود", exact: true }),
  ).toBeEnabled();
});

test("laptop login fits without scrolling with SSO and an error visible", async ({
  page,
}) => {
  await page.setViewportSize({ width: 594, height: 623 });
  await page.route("**/api/auth/me", (route) =>
    route.fulfill({ status: 401, json: { detail: "unauthorized" } }),
  );
  await page.route("**/api/auth/options", (route) =>
    route.fulfill({ json: { sso_enabled: true } }),
  );
  await page.goto(appPath("/login/?error=sso"));
  await expect(page.getByRole("link", { name: "ورود سازمانی" })).toBeVisible();
  await expect(
    page.getByText("ورود سازمانی ناموفق بود. دوباره امتحان کنید."),
  ).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  for (const viewport of [
    { width: 594, height: 623 },
    { width: 1280, height: 600 },
  ]) {
    await page.setViewportSize(viewport);
    for (const selector of ["html", ".login-page", ".login-form-side"]) {
      await expect
        .poll(
          () => page.locator(selector).evaluate(
            (element) => element.scrollHeight - element.clientHeight,
          ),
          { message: `${selector} overflow at ${viewport.width}×${viewport.height}` },
        )
        .toBe(0);
    }
    await expect(page.locator(".login-help")).toBeInViewport({ ratio: 1 });
  }
});

test("login tabs from username to password and highlights the whole field", async ({
  page,
}) => {
  await page.route("**/api/auth/me", (route) =>
    route.fulfill({ status: 401, json: { detail: "unauthorized" } }),
  );
  await page.goto(appPath("/login/"));
  const username = page.getByLabel("نام کاربری", { exact: true });
  const password = page.getByLabel("رمز عبور", { exact: true });
  const reveal = page.getByRole("button", { name: "نمایش رمز عبور" });
  const usernameField = page
    .locator(".input-with-icon")
    .filter({ has: username });
  const passwordField = page
    .locator(".input-with-icon")
    .filter({ has: password });
  await expect(username).toBeEnabled();
  const passwordBox = (await password.boundingBox())!;
  const revealBox = (await reveal.boundingBox())!;
  const lockBox = (await passwordField.locator(":scope > svg").boundingBox())!;
  expect(revealBox.x).toBeGreaterThan(passwordBox.x + passwordBox.width - 1);
  expect(lockBox.x).toBeGreaterThan(revealBox.x + revealBox.width - 1);
  await username.focus();
  await expect(usernameField).toHaveCSS("outline-style", "solid");
  await expect(username).toHaveCSS("outline-style", "none");
  await page.keyboard.press("Tab");
  await expect(password).toBeFocused();
  await expect(passwordField).toHaveCSS("outline-style", "solid");
  await expect(password).toHaveCSS("outline-style", "none");
  await expect(usernameField).toHaveCSS("outline-style", "none");
  await page.keyboard.press("Tab");
  await expect(reveal).toBeFocused();
  await page.keyboard.press("Space");
  await expect(password).toHaveAttribute("type", "text");
  await expect(
    page.getByRole("button", { name: "پنهان کردن رمز عبور" }),
  ).toBeFocused();
});

test("autofill retains the login field surface color", async ({ page }) => {
  await page.route("**/api/auth/me", (route) =>
    route.fulfill({ status: 401, json: { detail: "unauthorized" } }),
  );
  await page.goto(appPath("/login/"));
  await expect(page.getByLabel("نام کاربری", { exact: true })).toBeEnabled();

  const session = await page.context().newCDPSession(page);
  await session.send("DOM.enable");
  await session.send("CSS.enable");
  const { root } = await session.send("DOM.getDocument");
  for (const selector of ["#login-username", "#login-password"]) {
    const { nodeId } = await session.send("DOM.querySelector", { nodeId: root.nodeId, selector });
    await session.send("CSS.forcePseudoState", { nodeId, forcedPseudoClasses: ["autofill"] });
    await expect(page.locator(selector)).toHaveCSS("box-shadow", /rgb\(255, 255, 255\).*1000px inset/);
  }
  await session.detach();
});
