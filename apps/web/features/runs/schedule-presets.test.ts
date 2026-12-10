import { describe, expect, it } from "vitest";

import {
  DEFAULT_CHOICE,
  choiceFromParams,
  choiceFromSchedule,
  describeInterval,
  describeRuns,
  scheduleFromChoice,
  scheduleParams,
} from "@/features/runs/schedule-presets";

describe("schedule presets", () => {
  it("maps presets to the API's minutes and run counts", () => {
    expect(scheduleFromChoice({ ...DEFAULT_CHOICE, frequency: "hourly", runs: "10" }).value).toEqual({
      interval_minutes: 60,
      max_runs: 10,
    });
    expect(scheduleFromChoice({ ...DEFAULT_CHOICE, frequency: "6h", runs: "forever" }).value).toEqual({
      interval_minutes: 360,
      max_runs: null,
    });
    expect(scheduleFromChoice({ ...DEFAULT_CHOICE, frequency: "daily", runs: "30" }).value).toEqual({
      interval_minutes: 1440,
      max_runs: 30,
    });
  });

  it("converts custom units and enforces the 15-minute minimum", () => {
    const custom = (customAmount: string, customUnit: "minutes" | "hours" | "days") =>
      scheduleFromChoice({ ...DEFAULT_CHOICE, frequency: "custom", customAmount, customUnit });
    expect(custom("3", "hours").value?.interval_minutes).toBe(180);
    expect(custom("2", "days").value?.interval_minutes).toBe(2880);
    expect(custom("15", "minutes").value?.interval_minutes).toBe(15);
    expect(custom("14", "minutes").errors.interval_minutes).toMatch(/15 minutes/);
    expect(custom("1.5", "hours").errors.interval_minutes).toBe("Enter a whole number.");
    expect(custom("", "hours").errors.interval_minutes).toBeDefined();
    expect(custom("400", "days").errors.interval_minutes).toMatch(/once a year/);
    const runs = scheduleFromChoice({ ...DEFAULT_CHOICE, runs: "custom", customRuns: "0" });
    expect(runs.errors.max_runs).toBe("Enter 1 or more.");
    expect(runs.value).toBeUndefined();
  });

  it("opens existing schedules on their preset, or on Custom", () => {
    expect(choiceFromSchedule(360, null)).toMatchObject({ frequency: "6h", runs: "forever" });
    expect(choiceFromSchedule(180, 7)).toMatchObject({
      frequency: "custom",
      customAmount: "3",
      customUnit: "hours",
      runs: "custom",
      customRuns: "7",
    });
    expect(choiceFromSchedule(45, 30)).toMatchObject({ customAmount: "45", customUnit: "minutes", runs: "30" });
    expect(choiceFromSchedule(4320, 10)).toMatchObject({ customAmount: "3", customUnit: "days", runs: "10" });
    expect(choiceFromSchedule(null, null)).toEqual(DEFAULT_CHOICE);
  });

  it("round-trips through URL parameters", () => {
    const value = { interval_minutes: 360, max_runs: 10 };
    expect(scheduleParams(value)).toBe("every=360&runs=10");
    expect(choiceFromParams("360", "10")).toMatchObject({ frequency: "6h", runs: "10" });
    expect(choiceFromParams("1440", "0")).toMatchObject({ frequency: "daily", runs: "forever" });
    expect(choiceFromParams(null, "10")).toBeNull();
    expect(choiceFromParams("5", null)).toBeNull();
    expect(choiceFromParams("abc", null)).toBeNull();
  });

  it("describes schedules in words", () => {
    expect(describeInterval(60)).toBe("Every hour");
    expect(describeInterval(360)).toBe("Every 6 hours");
    expect(describeInterval(1440)).toBe("Daily");
    expect(describeInterval(120)).toBe("Every 2 hours");
    expect(describeInterval(45)).toBe("Every 45 minutes");
    expect(describeInterval(2880)).toBe("Every 2 days");
    expect(describeRuns(null)).toBe("keeps running");
    expect(describeRuns(1)).toBe("stops after 1 run");
  });
});
