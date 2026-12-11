import { randomUUID } from "node:crypto";

import type { Browser, BrowserContext, Page } from "@playwright/test";

import { apiAs, expect as baseExpect, signInAs, test } from "./fixtures";

// The PMO agent's chat on a project, end to end over the real API and the product worker with
// the fake AI backend: a turn is queued as a job, the worker streams its events and the fake
// backend answers every question with "Fake answer." and no tool calls. ali (contracts manager)
// asks; a conversation is private to its owner, so pat sees none of ali's. Needs the "pmo"
// licence module (the default of e2e/licence.ts).

test.describe.configure({ mode: "serial" });

// The answer comes from the worker: generous, like the other worker-backed specs.
const expect = baseExpect.configure({ timeout: 60_000 });
const TAG = randomUUID().slice(0, 8);
const QUESTION = `How is the finish date holding up? (${TAG})`;
const FAKE_ANSWER = "Fake answer.";

let ali: { context: BrowserContext; page: Page };
let pat: { context: BrowserContext; page: Page };
let projectId: string;

const overview = (id: string) => `/en/projects/${encodeURIComponent(id)}/overview`;

async function signIn(browser: Browser, who: "ali" | "pat") {
  return signInAs(browser, who, "/en/projects");
}

/** The open assistant drawer. */
const panel = (page: Page) => page.getByRole("dialog", { name: "PMO assistant" });

async function openAssistant(page: Page) {
  await page.goto(overview(projectId));
  await page.getByRole("button", { name: "Ask the PMO Agent" }).click();
  await expect(panel(page)).toBeVisible();
  await expect(panel(page).getByText("Ask about this project")).toBeVisible();
}

test.beforeAll(async ({ browser }) => {
  ali = await signIn(browser, "ali");
  pat = await signIn(browser, "pat");
  const project = await apiAs(ali.page).post<{ id: string }>("/projects", {
    name: `Agent tower ${TAG}`,
    code: `AG-${TAG}`,
    contract_role: "contractor",
  });
  projectId = project.id;
});

test.afterAll(async () => {
  await ali?.context.close();
  await pat?.context.close();
});

test("a new conversation starts with the project's starter questions", async () => {
  const { page } = ali;
  await openAssistant(page);
  const drawer = panel(page);
  await expect(drawer.getByText("Try asking")).toBeVisible();
  const starters = drawer.getByTestId("starters").getByRole("button");
  await expect(starters).toHaveText([
    "Why is the project late?",
    "How is the CPI trending?",
    "Which notices are due this week?",
    "What decisions do I need to take?",
  ]);
  // Nothing to send yet.
  await expect(drawer.getByRole("button", { name: "Send" })).toBeDisabled();

  // Escape closes the drawer.
  await page.keyboard.press("Escape");
  await expect(panel(page)).toHaveCount(0);
});

test("ali asks a question and the answer is streamed in", async () => {
  test.setTimeout(180_000);
  const { page } = ali;
  await openAssistant(page);
  const drawer = panel(page);

  await drawer.getByLabel("Your message").fill(QUESTION);
  await drawer.getByRole("button", { name: "Send" }).click();

  const conversation = drawer.getByTestId("agent-conversation");
  await expect(conversation.getByTestId("user-message")).toContainText(QUESTION);
  const turn = conversation.getByTestId("agent-message");
  await expect(turn.getByTestId("answer")).toContainText(FAKE_ANSWER);
  // The turn ends: the AI notice shows, the box is free again and the screen reader is told.
  await expect(
    turn.getByText("AI-generated from this tool's records. Check the cited sources."),
  ).toBeVisible();
  await expect(drawer.getByTestId("agent-announce")).toHaveText("The answer is ready.");
  await expect(drawer.getByLabel("Your message")).toHaveValue("");
  // The fake answer has no figure to back, so nothing is flagged as unbacked.
  await expect(drawer.getByTestId("flags-note")).toHaveCount(0);
  // The starters leave once the conversation has messages.
  await expect(drawer.getByTestId("starters")).toHaveCount(0);
});

test("the conversation is kept: listed under Conversations and read again after a reload", async () => {
  test.setTimeout(120_000);
  const { page } = ali;
  await openAssistant(page);
  const drawer = panel(page);

  await drawer.getByRole("button", { name: "Conversations" }).click();
  const item = drawer.getByTestId("pmo-agent-conversations").getByRole("button", {
    name: new RegExp(TAG),
  });
  await expect(item).toBeVisible();
  await item.click();

  const conversation = drawer.getByTestId("agent-conversation");
  await expect(conversation.getByTestId("user-message")).toContainText(QUESTION);
  await expect(conversation.getByTestId("agent-message").getByTestId("answer")).toContainText(
    FAKE_ANSWER,
  );

  // A follow-up goes into the same conversation.
  await drawer.getByLabel("Your message").fill(`And the cost? (${TAG})`);
  await drawer.getByRole("button", { name: "Send" }).click();
  await expect(conversation.getByTestId("user-message")).toHaveCount(2);
  await expect(conversation.getByTestId("agent-message")).toHaveCount(2);
  await expect(
    conversation.getByTestId("agent-message").last().getByTestId("answer"),
  ).toContainText(FAKE_ANSWER);
  await expect(drawer.getByTestId("agent-announce")).toHaveText("The answer is ready.");
});

test("a starter question can be sent with one click, in a new conversation", async () => {
  test.setTimeout(180_000);
  const { page } = ali;
  await openAssistant(page);
  const drawer = panel(page);
  await drawer.getByRole("button", { name: "Why is the project late?" }).click();

  const conversation = drawer.getByTestId("agent-conversation");
  await expect(conversation.getByTestId("user-message")).toContainText("Why is the project late?");
  await expect(conversation.getByTestId("agent-message").getByTestId("answer")).toContainText(
    FAKE_ANSWER,
  );

  // Two conversations of ali's about this project now.
  await drawer.getByRole("button", { name: "Conversations" }).click();
  await expect(drawer.getByTestId("pmo-agent-conversations").getByRole("button")).toHaveCount(2);
});

test("a conversation is private: pat sees none of ali's", async () => {
  const { page } = pat;
  await openAssistant(page);
  const drawer = panel(page);
  await drawer.getByRole("button", { name: "Conversations" }).click();
  await expect(drawer.getByText("No conversations yet.")).toBeVisible();
  await expect(drawer.getByTestId("starters")).toBeVisible();
});
