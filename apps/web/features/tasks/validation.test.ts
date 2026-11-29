import { describe, expect, it } from "vitest";

import { hintsToForm, toTaskInput, validateTaskForm } from "@/features/tasks/validation";

const valid = {
  title: "India AI startups",
  objective: "Find 50 AI startups in India",
  description: "",
  projectId: "",
};

describe("validateTaskForm", () => {
  it("accepts a valid task", () => {
    expect(validateTaskForm(valid)).toEqual({});
  });

  it("requires a title and a long-enough objective", () => {
    const errors = validateTaskForm({ ...valid, title: "   ", objective: "short" });
    expect(errors.title).toMatch(/required/i);
    expect(errors.objective).toMatch(/at least 10/);
  });

  it("enforces maximum lengths", () => {
    const errors = validateTaskForm({ ...valid, title: "x".repeat(201) });
    expect(errors.title).toMatch(/at most 200/);
  });
});

describe("toTaskInput", () => {
  it("trims values and converts blanks to null", () => {
    expect(
      toTaskInput({ title: "  T  ", objective: "  objective text  ", description: "  ", projectId: "" }),
    ).toEqual({ title: "T", objective: "objective text", description: null, project_id: null });
  });
});

describe("planning hints", () => {
  const hints = {
    targetCount: "25",
    requiredFields: "Company name, website\n total funding ",
    verificationRequirements: "  Two sources  ",
    scopeConstraints: "",
    maxEntities: "",
    maxMinutes: "60",
    maxCost: "2.5",
  };

  it("converts hints to the API format", () => {
    const input = toTaskInput({ ...valid, hints });
    expect(input.hints).toEqual({
      target_count: 25,
      required_fields: ["Company name", "website", "total funding"],
      verification_requirements: "Two sources",
      scope_constraints: null,
      max_target_entities: null,
      max_execution_minutes: 60,
      max_ai_cost_usd: 2.5,
    });
  });

  it("validates hint numbers", () => {
    const errors = validateTaskForm({
      ...valid,
      hints: { ...hints, targetCount: "0", maxMinutes: "1.5", maxCost: "-1" },
    });
    expect(errors.targetCount).toMatch(/at least 1/);
    expect(errors.maxMinutes).toMatch(/whole number/);
    expect(errors.maxCost).toMatch(/0 or more/);
  });

  it("round-trips hints from the API into the form", () => {
    expect(
      hintsToForm({
        target_count: 10,
        required_fields: ["company_name", "website"],
        verification_requirements: null,
        scope_constraints: "Only India",
        max_target_entities: 20,
        max_execution_minutes: null,
        max_ai_cost_usd: 0,
      }),
    ).toEqual({
      targetCount: "10",
      requiredFields: "company_name, website",
      verificationRequirements: "",
      scopeConstraints: "Only India",
      maxEntities: "20",
      maxMinutes: "",
      maxCost: "0",
    });
  });

  it("leaves hints out when the form has none", () => {
    expect(toTaskInput(valid)).not.toHaveProperty("hints");
  });
});
