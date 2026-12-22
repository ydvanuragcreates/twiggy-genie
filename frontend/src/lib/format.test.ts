import { describe, expect, it } from "vitest";

import { timeOfDaySuggestions } from "./format";
import { speechText } from "./speech";

const at = (h: number) => new Date(2026, 11, 21, h, 30);

describe("timeOfDaySuggestions", () => {
  it.each([
    [8, "Breakfast ideas"],
    [13, "Lunch ideas"],
    [17, "Tea-time snacks"],
    [21, "Dinner ideas"],
    [1, "Late-night cravings"],
  ])("at %i:30 suggests %s", (hour, label) => {
    const s = timeOfDaySuggestions(at(hour));
    expect(s.label).toBe(label);
    expect(s.items).toHaveLength(2);
  });
});

describe("speechText", () => {
  it("reads replies without Markdown and with rupees spoken out", () => {
    expect(speechText("1. **Masala Dosa** · ₹272\n- **Idli** ₹1,050\n\nShall I add it?")).toBe(
      "Masala Dosa · 272 rupees Idli 1,050 rupees Shall I add it?",
    );
  });
});
