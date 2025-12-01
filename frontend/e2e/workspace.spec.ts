import { test, expect } from "@playwright/test";

test("the upload workspace is responsive and validates a chosen PDF", async ({
  page,
}) => {
  const config = {
    title: "Research in Conversation",
    host: "Alex",
    guests: ["Sam"],
    tone: "conversational",
    audience: "general",
    style: "interview",
    target_words: 1200,
    words_per_minute: 145,
    word_tolerance: 0.2,
  };
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const body =
      path === "/api/session"
        ? { authenticated: true, authentication_required: false }
        : path === "/api/capabilities"
          ? {
              generation_ready: true,
              gtts_ready: true,
              elevenlabs_ready: false,
              max_upload_bytes: 20971520,
              defaults: config,
              tones: ["conversational", "curious"],
              styles: ["interview", "panel"],
              audiences: ["general", "students"],
              gtts_accents: ["us", "co.uk", "com.au", "ca", "co.in"],
            }
          : { items: [], total: 0 };
    await route.fulfill({ json: body });
  });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "A paper worth listening to." }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Create transcript" }),
  ).toBeDisabled();
  await page.getByLabel("Research paper PDF").setInputFiles({
    name: "research.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-browser-fixture"),
  });
  await expect(page.getByText("research.pdf", { exact: true })).toHaveCount(2);
  await page.getByRole("button", { name: /^Quick/ }).click();
  await expect(
    page.getByRole("region", { name: "Episode summary" }),
  ).toContainText("~2 minutes");
  await page.getByRole("button", { name: "Add a guest" }).click();
  await expect(page.getByLabel("Guest 2 name")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Create transcript" }),
  ).toBeEnabled();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1,
  );
  expect(overflow).toBe(false);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: `../runs/ui/workspace-${test.info().project.name}.png`,
    fullPage: true,
  });
});
