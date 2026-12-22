// End-to-end smoke test of the Genie web app in a real browser, against a running backend
// with a configured LLM. It signs up a new user, chats, adds from a dish card, orders through
// the chat's preview + confirmation and through the cart dialog, and saves screenshots.
//
//   npx playwright install chromium            # once
//   E2E_BASE_URL=http://localhost:3000 node scripts/e2e-smoke.mjs [screenshot-dir]
//
// It places two real orders for the new test user and spends a few LLM calls.
import { mkdirSync } from "node:fs";

import { chromium } from "playwright";

const BASE = (process.env.E2E_BASE_URL || "http://localhost:3000").replace(/\/$/, "");
const OUT = process.argv[2] ?? "e2e-screenshots";
mkdirSync(OUT, { recursive: true });
const log = (...a) => console.log(...a);

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const consoleErrors = [];
page.on("console", (m) => m.type() === "error" && consoleErrors.push(m.text()));
page.on("pageerror", (e) => consoleErrors.push(String(e)));
// Live order tracking keeps a stream open, so the test never waits for "network idle".
const orderStreams = new Set();
page.on("request", (r) => /\/api\/orders\/[^/]+\/events$/.test(r.url()) && orderStreams.add(r.url()));

async function waitForGenie(timeout = 120_000) {
  // While Genie replies the composer shows "Stop"; when done, "Send" is back.
  await page.getByRole("button", { name: "Stop" }).waitFor({ state: "visible", timeout: 10_000 }).catch(() => {});
  await page.getByRole("button", { name: "Send" }).waitFor({ state: "visible", timeout });
}

async function traces() {
  // "ok: Placed the order", "refused: ...", "running: ..." (the status is the step's data-status).
  const steps = page.locator("section[aria-label='Chat with Genie'] li[data-status]");
  return steps.evaluateAll((els) =>
    els.map((el) => `${el.dataset.status}: ${el.querySelector("button")?.innerText.replace(/\s+/g, " ").trim()}`),
  );
}

async function say(text) {
  await page.getByLabel("Message Genie").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
  await waitForGenie();
}

// 1. Sign up with a profile
const email = `genie-test-${Date.now()}@example.com`;
await page.goto(`${BASE}/signup`);
await page.getByLabel("Email", { exact: true }).fill(email);
await page.getByLabel("Password", { exact: true }).fill("correct-horse-battery");
await page.getByLabel("Name", { exact: true }).fill("Asha Rao");
await page.getByRole("radio", { name: "Vegetarian", exact: true }).check();
await page.getByRole("checkbox", { name: "Peanut", exact: true }).check();
await page.getByLabel("City").selectOption("Bengaluru");
await page.getByRole("button", { name: "Create account" }).click();
await page.getByRole("heading", { name: /Hey Asha! What are you craving today\?/ }).waitFor({ timeout: 20_000 });
log("1. signed up and landed on chat:", email);
await page.screenshot({ path: `${OUT}/01-empty.png` });

// 2. A suggestion chip -> Genie searches
await page.getByRole("button", { name: /Something spicy under ₹300/ }).click();
await waitForGenie();
log("2. traces:", await traces());
const cards = await page.getByRole("button", { name: /^Add .* to cart$/ }).count();
log("   dish cards with Add buttons:", cards);
await page.screenshot({ path: `${OUT}/02-search.png` });

// 3. Add from a dish card (REST) -> cart panel updates
await page.getByRole("button", { name: /^Add .* to cart$/ }).first().click();
await page.getByRole("button", { name: /^Review order/ }).waitFor({ timeout: 10_000 });
const cartText = (await page.getByLabel("Your cart").innerText()).replace(/\s+/g, " ");
log("3. cart after Add:", cartText.slice(0, 160));

// 4. Order through chat: preview card -> quick reply yes -> order tracker
await say("Order it");
log("4. traces:", (await traces()).slice(-3));
let placed = false;
for (let i = 0; i < 3 && !placed; i++) {
  const yes = page.getByRole("button", { name: /^Confirm order/ });
  if (await yes.count()) {
    await page.screenshot({ path: `${OUT}/03-preview.png` });
    await yes.last().click();
    await waitForGenie();
  } else {
    await say("yes");
  }
  placed = (await traces()).some((t) => t.startsWith("ok: Placed the order"));
}
log("   placed via chat:", placed, "| last traces:", (await traces()).slice(-2));
await page.waitForTimeout(500);
await page.screenshot({ path: `${OUT}/04-placed.png` });

// 5. Cart checkout dialog (no LLM): add, preview, place
await page.getByRole("button", { name: /^Add .* to cart$/ }).first().click();
await page.getByRole("button", { name: /^Review order/ }).click();
const dialog = page.getByRole("dialog");
await dialog.getByRole("button", { name: /^Confirm order, / }).waitFor({ timeout: 10_000 });
await page.screenshot({ path: `${OUT}/05-dialog.png` });
await dialog.getByRole("button", { name: /^Confirm order, / }).click();
await dialog.getByRole("heading", { name: "Order placed" }).waitFor({ timeout: 10_000 });
log("5. placed via the cart dialog");
await dialog.getByRole("button", { name: "Done" }).click();

// 6. Other pages
for (const [path, name, heading] of [
  ["/orders", "06-orders", "Your orders"],
  ["/profile", "07-profile", "Preferences"],
  ["/connect", "08-connect", "Use Twiggy in your AI assistant"],
]) {
  await page.goto(`${BASE}${path}`);
  await page.getByRole("heading", { name: heading }).waitFor({ timeout: 15_000 });
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${OUT}/${name}.png`, fullPage: false });
}
// Explore: real search results, then a full menu
await page.goto(`${BASE}/explore`);
await page.getByRole("heading", { name: "Explore restaurants" }).waitFor({ timeout: 15_000 });
await page.getByRole("button", { name: "View full menu" }).first().waitFor({ timeout: 15_000 });
const exploreCards = await page.getByRole("button", { name: "View full menu" }).count();
await page.waitForTimeout(800);
await page.screenshot({ path: `${OUT}/11-explore.png` });
await page.getByRole("button", { name: "View full menu" }).first().click();
await page.getByRole("button", { name: "All restaurants" }).waitFor({ timeout: 15_000 });
await page.getByRole("button", { name: /^Add .* to cart$/ }).first().waitFor({ timeout: 15_000 });
const menuDishes = await page.getByRole("button", { name: /^Add .* to cart$/ }).count();
await page.waitForTimeout(800);
await page.screenshot({ path: `${OUT}/12-menu.png` });
log("6b. explore: restaurants", exploreCards, "| menu dishes shown", menuDishes);
if (!exploreCards || !menuDishes) throw new Error("Explore page showed no restaurants or dishes");

await page.goto(`${BASE}/orders`);
await page.getByText("Delivering to").first().waitFor({ timeout: 15_000 });
log("6. orders on /orders:", await page.getByText("Delivering to").count(), "| live order streams opened:", orderStreams.size);

// 7. Reload: transcript restored from the server
await page.goto(BASE);
await page.getByRole("button", { name: /Something spicy under ₹300/ }).waitFor({ state: "detached", timeout: 15_000 }).catch(() => {});
await page.locator("section[aria-label='Chat with Genie'] li[data-status]").first().waitFor({ state: "attached", timeout: 15_000 });
log("7. after reload, traces restored:", (await traces()).length);

// 8. Order again (G2): a new chat shows the usual order; one tap refills the cart
await page.getByRole("button", { name: "Clear" }).click().catch(() => {});
await page.getByRole("button", { name: /^New (order )?chat$/ }).first().click();
await page.getByRole("heading", { name: "Order again" }).waitFor({ timeout: 15_000 });
await page.waitForTimeout(500);
await page.screenshot({ path: `${OUT}/10-order-again.png` });
await page.getByRole("button", { name: /^Add my usual from .* to cart$/ }).first().click();
await page.getByRole("button", { name: /^Review order/ }).waitFor({ timeout: 10_000 });
const reordered = (await page.getByLabel("Your cart").innerText()).replace(/\s+/g, " ");
const reorderOk = reordered.includes("Total");
log("8. order again -> cart:", reorderOk, "|", reordered.slice(0, 100));

// 9. Mobile layout
await page.setViewportSize({ width: 390, height: 844 });
await page.screenshot({ path: `${OUT}/09-mobile.png` });
await page.getByRole("navigation", { name: "Primary" }).getByRole("button", { name: /^Open cart/ }).click();
await page.getByRole("button", { name: /^Review order/ }).waitFor({ timeout: 10_000 });
await page.waitForTimeout(400);
await page.screenshot({ path: `${OUT}/13-mobile-cart.png` });
await page.keyboard.press("Escape");

// 10. No sideways scrolling on any page, at phone, tablet and desktop widths
const overflow = [];
for (const [w, h] of [[390, 844], [820, 1180], [1280, 800]]) {
  await page.setViewportSize({ width: w, height: h });
  for (const path of ["/", "/explore", "/orders", "/profile", "/connect"]) {
    await page.goto(`${BASE}${path}`);
    await page.locator("main").first().waitFor({ timeout: 15_000 });
    await page.waitForTimeout(900);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    if (wide > 0) overflow.push(`${path}@${w}px: ${wide}px`);
    if (w === 820 && path === "/") await page.screenshot({ path: `${OUT}/14-tablet.png` });
  }
}
log("10. horizontal overflow:", overflow.length ? overflow : "none");
if (overflow.length) consoleErrors.push(`horizontal overflow: ${overflow.join(", ")}`);

log("console errors:", consoleErrors.length ? consoleErrors : "none");
log("test user:", email);
await browser.close();
if (!placed || !reorderOk || orderStreams.size === 0 || consoleErrors.length) {
  console.error("SMOKE TEST FAILED");
  process.exit(1);
}
log("SMOKE TEST PASSED");
