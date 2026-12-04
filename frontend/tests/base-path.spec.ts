import { test, expect } from "@playwright/test";
import { appPath, basePath } from "./paths";
test("prefixed scripts, styles, font, image and same-origin API", async ({
  page,
}) => {
  const failures: string[] = [],
    requested: string[] = [];
  page.on("request", (req) => requested.push(new URL(req.url()).pathname));
  page.on("response", (res) => {
    if (res.status() >= 400) failures.push(res.url());
  });
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    expect(path.startsWith(appPath("/api/"))).toBeTruthy();
    if (path.endsWith("/public/logo"))
      return route.fulfill({
        path: "public/atlas-orb.png",
        contentType: "image/png",
      });
    const body = path.endsWith("/auth/options")
      ? { sso_enabled: true }
      : path.endsWith("/public/branding")
        ? {
            name: "Test",
            tagline: "Test",
            logo_url: appPath("/api/public/logo"),
          }
        : {};
    return route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
  await page.goto(appPath("/login/"));
  await page.evaluate(() => document.fonts.ready);
  const backgroundPath = appPath("/atlas-sign-in-petrochemical.webp");
  const background = page.locator(".login-visual img");
  await expect(background).toHaveAttribute("src", backgroundPath);
  await expect(background).toBeVisible();
  await expect
    .poll(() => background.evaluate((image) => (image as HTMLImageElement).naturalWidth))
    .toBeGreaterThan(0);
  expect(requested).toContain(backgroundPath);
  const iconPath = appPath("/atlas-orb.png");
  await expect(page.locator('link[rel="icon"]')).toHaveAttribute(
    "href",
    iconPath,
  );
  const icon = await page.request.get(iconPath);
  expect(icon.ok()).toBeTruthy();
  expect(icon.headers()["content-type"]).toContain("image/png");
  await expect(page.locator('a[href$="/api/auth/sso/login"]')).toHaveAttribute(
    "href",
    appPath("/api/auth/sso/login"),
  );
  for (const extension of [".js", ".css", ".woff2"])
    expect(
      requested.some(
        (path) =>
          path.startsWith(basePath + "/_next/static/") &&
          path.endsWith(extension),
      ),
    ).toBeTruthy();
  expect(requested).toContain(appPath("/api/public/logo"));
  expect(failures).toEqual([]);
});
