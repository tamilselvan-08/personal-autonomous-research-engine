/**
 * Human schedule presets. The API keeps `interval_minutes` / `max_runs`; people pick
 * "Every 6 hours" and "10 runs" and never do minute maths.
 */

export const MIN_INTERVAL_MINUTES = 15;
export const MAX_INTERVAL_MINUTES = 60 * 24 * 366;

export type FrequencyPreset = "hourly" | "6h" | "daily" | "weekly" | "custom";
export type RunsPreset = "10" | "30" | "forever" | "custom";
export type IntervalUnit = "minutes" | "hours" | "days";

export const FREQUENCIES: { id: Exclude<FrequencyPreset, "custom">; label: string; minutes: number }[] = [
  { id: "hourly", label: "Every hour", minutes: 60 },
  { id: "6h", label: "Every 6 hours", minutes: 360 },
  { id: "daily", label: "Daily", minutes: 1440 },
  { id: "weekly", label: "Weekly", minutes: 10080 },
];

export const RUN_LIMITS: { id: Exclude<RunsPreset, "custom">; label: string; runs: number | null }[] = [
  { id: "10", label: "10 runs", runs: 10 },
  { id: "30", label: "30 runs", runs: 30 },
  { id: "forever", label: "Keep running", runs: null },
];

const UNIT_MINUTES: Record<IntervalUnit, number> = { minutes: 1, hours: 60, days: 1440 };

export interface ScheduleChoice {
  frequency: FrequencyPreset;
  customAmount: string;
  customUnit: IntervalUnit;
  runs: RunsPreset;
  customRuns: string;
}

export const DEFAULT_CHOICE: ScheduleChoice = {
  frequency: "daily",
  customAmount: "2",
  customUnit: "hours",
  runs: "10",
  customRuns: "5",
};

export interface ScheduleValue {
  interval_minutes: number;
  max_runs: number | null;
}

export type ScheduleErrors = Partial<Record<"interval_minutes" | "max_runs", string>>;

/** The choice that shows an existing schedule: its preset if one matches, else Custom. */
export function choiceFromSchedule(interval: number | null | undefined, maxRuns: number | null | undefined): ScheduleChoice {
  const choice = { ...DEFAULT_CHOICE };
  if (interval != null) {
    const preset = FREQUENCIES.find((f) => f.minutes === interval);
    if (preset) choice.frequency = preset.id;
    else {
      choice.frequency = "custom";
      const unit: IntervalUnit = interval % 1440 === 0 ? "days" : interval % 60 === 0 ? "hours" : "minutes";
      choice.customUnit = unit;
      choice.customAmount = String(interval / UNIT_MINUTES[unit]);
    }
  }
  if (interval != null || maxRuns != null) {
    const limit = RUN_LIMITS.find((r) => r.runs === (maxRuns ?? null));
    if (limit) choice.runs = limit.id;
    else {
      choice.runs = "custom";
      choice.customRuns = String(maxRuns);
    }
  }
  return choice;
}

/** URL shorthand (`every`, `runs`) -> a choice; unknown values fall back to the defaults. */
export function choiceFromParams(every: string | null, runs: string | null): ScheduleChoice | null {
  if (!every) return null;
  const minutes = Number(every);
  if (!Number.isInteger(minutes) || minutes < MIN_INTERVAL_MINUTES) return null;
  const max = runs == null || runs === "" || runs === "0" ? null : Number(runs);
  return choiceFromSchedule(minutes, max != null && Number.isInteger(max) && max > 0 ? max : null);
}

export function scheduleFromChoice(choice: ScheduleChoice): { value?: ScheduleValue; errors: ScheduleErrors } {
  const errors: ScheduleErrors = {};
  let interval: number;
  if (choice.frequency === "custom") {
    const amount = Number(choice.customAmount);
    interval = amount * UNIT_MINUTES[choice.customUnit];
    if (!choice.customAmount.trim() || !Number.isInteger(amount) || amount < 1)
      errors.interval_minutes = "Enter a whole number.";
    else if (interval < MIN_INTERVAL_MINUTES)
      errors.interval_minutes = `Runs can be at most every ${MIN_INTERVAL_MINUTES} minutes.`;
    else if (interval > MAX_INTERVAL_MINUTES) errors.interval_minutes = "Choose at most once a year.";
  } else {
    interval = FREQUENCIES.find((f) => f.id === choice.frequency)!.minutes;
  }
  let maxRuns: number | null;
  if (choice.runs === "custom") {
    maxRuns = Number(choice.customRuns);
    if (!choice.customRuns.trim() || !Number.isInteger(maxRuns) || maxRuns < 1)
      errors.max_runs = "Enter 1 or more.";
  } else {
    maxRuns = RUN_LIMITS.find((r) => r.id === choice.runs)!.runs;
  }
  if (Object.keys(errors).length) return { errors };
  return { value: { interval_minutes: interval, max_runs: maxRuns }, errors };
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** "Every hour", "Every 6 hours", "Daily", "Every 45 minutes", "Every 2 days". */
export function describeInterval(minutes: number): string {
  const preset = FREQUENCIES.find((f) => f.minutes === minutes);
  if (preset) return preset.label;
  if (minutes % 1440 === 0) return `Every ${plural(minutes / 1440, "day")}`;
  if (minutes % 60 === 0) return `Every ${plural(minutes / 60, "hour")}`;
  return `Every ${plural(minutes, "minute")}`;
}

export function describeRuns(maxRuns: number | null | undefined): string {
  return maxRuns ? `stops after ${plural(maxRuns, "run")}` : "keeps running";
}

/** For links: `every` and `runs` query values (runs=0 means keep running). */
export function scheduleParams(value: ScheduleValue): string {
  return `every=${value.interval_minutes}&runs=${value.max_runs ?? 0}`;
}
