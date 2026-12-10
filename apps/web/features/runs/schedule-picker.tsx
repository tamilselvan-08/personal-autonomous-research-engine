"use client";

import { Input, NativeSelect } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import {
  FREQUENCIES,
  RUN_LIMITS,
  type FrequencyPreset,
  type IntervalUnit,
  type RunsPreset,
  type ScheduleChoice,
  type ScheduleErrors,
} from "@/features/runs/schedule-presets";

/** "How often" and "how many times", as presets with a Custom escape hatch. */
export function SchedulePicker({
  value,
  onChange,
  errors = {},
  idPrefix = "schedule",
}: {
  value: ScheduleChoice;
  onChange: (value: ScheduleChoice) => void;
  errors?: ScheduleErrors;
  idPrefix?: string;
}) {
  const set = (patch: Partial<ScheduleChoice>) => onChange({ ...value, ...patch });
  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <p className="text-[13px] font-medium" id={`${idPrefix}-frequency-label`}>
          How often
        </p>
        <Segmented<FrequencyPreset>
          label="How often"
          value={value.frequency}
          onChange={(frequency) => set({ frequency })}
          options={[
            ...FREQUENCIES.map((f) => ({ value: f.id, label: f.label })),
            { value: "custom" as const, label: "Custom" },
          ]}
        />
        {value.frequency === "custom" ? (
          <div className="flex items-center gap-2">
            <label htmlFor={`${idPrefix}-amount`} className="text-[13px] text-muted-foreground">
              Every
            </label>
            <Input
              id={`${idPrefix}-amount`}
              aria-label="Repeat every"
              inputMode="numeric"
              className="w-20"
              value={value.customAmount}
              aria-invalid={!!errors.interval_minutes}
              onChange={(e) => set({ customAmount: e.target.value })}
            />
            <NativeSelect
              aria-label="Unit"
              className="w-28"
              value={value.customUnit}
              onChange={(e) => set({ customUnit: e.target.value as IntervalUnit })}
            >
              <option value="minutes">minutes</option>
              <option value="hours">hours</option>
              <option value="days">days</option>
            </NativeSelect>
          </div>
        ) : null}
        {errors.interval_minutes ? (
          <p role="alert" className="text-[13px] text-destructive">
            {errors.interval_minutes}
          </p>
        ) : null}
      </div>

      <div className="space-y-2">
        <p className="text-[13px] font-medium">How many runs</p>
        <Segmented<RunsPreset>
          label="How many runs"
          value={value.runs}
          onChange={(runs) => set({ runs })}
          options={[
            ...RUN_LIMITS.map((r) => ({ value: r.id, label: r.label })),
            { value: "custom" as const, label: "Custom" },
          ]}
        />
        {value.runs === "custom" ? (
          <div className="flex items-center gap-2">
            <Input
              id={`${idPrefix}-runs`}
              aria-label="Number of runs"
              inputMode="numeric"
              className="w-20"
              value={value.customRuns}
              aria-invalid={!!errors.max_runs}
              onChange={(e) => set({ customRuns: e.target.value })}
            />
            <span className="text-[13px] text-muted-foreground">runs, then stop</span>
          </div>
        ) : null}
        {errors.max_runs ? (
          <p role="alert" className="text-[13px] text-destructive">
            {errors.max_runs}
          </p>
        ) : null}
      </div>
    </div>
  );
}
