"use client";

import { ArrowUp, ChevronDown, Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { useProjectOptions } from "@/features/projects/hooks";
import { SchedulePicker } from "@/features/runs/schedule-picker";
import {
  DEFAULT_CHOICE,
  scheduleFromChoice,
  scheduleParams,
  type ScheduleChoice,
  type ScheduleErrors,
} from "@/features/runs/schedule-presets";
import { useCreateTask } from "@/features/tasks/hooks";
import { HintFields } from "@/features/tasks/task-form";
import {
  EMPTY_HINTS,
  TASK_LIMITS,
  toTaskInput,
  validateTaskForm,
  type HintFormValues,
  type TaskFormErrors,
} from "@/features/tasks/validation";
import { ApiError, errorMessage } from "@/lib/api-client";
import { useStaggerIn } from "@/lib/motion";

export type RunMode = "once" | "schedule";

const TITLE_MAX = 80;

/** A short title from the request: its first sentence, cut at a word, at most 80 chars. */
export function titleFromRequest(request: string): string {
  const text = request.replace(/\s+/g, " ").trim();
  if (!text) return "";
  const sentence = text.split(/(?<=[.!?])\s/)[0] ?? text;
  const clean = sentence.replace(/[.!?]+$/, "");
  if (clean.length <= TITLE_MAX) return clean;
  const cut = clean.slice(0, TITLE_MAX + 1);
  const space = cut.lastIndexOf(" ");
  return `${(space > 30 ? cut.slice(0, space) : cut.slice(0, TITLE_MAX)).replace(/[,;:\s]+$/, "")}…`;
}

const EXAMPLES = [
  "Find 20 Bengaluru AI startups with their website, founders and total funding.",
  "Compare the pricing and free tiers of the top 10 vector databases.",
  "Track new EV charging regulations in the EU each week.",
];

export function NewResearch({ projectId = "" }: { projectId?: string }) {
  const router = useRouter();
  const create = useCreateTask();
  const projects = useProjectOptions();
  const scope = useRef<HTMLDivElement>(null);
  useStaggerIn(scope);

  const [request, setRequest] = useState("");
  const [mode, setMode] = useState<RunMode>("once");
  const [schedule, setSchedule] = useState<ScheduleChoice>(DEFAULT_CHOICE);
  const [scheduleErrors, setScheduleErrors] = useState<ScheduleErrors>({});
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [titleEdited, setTitleEdited] = useState(false);
  const [notes, setNotes] = useState("");
  const [project, setProject] = useState(projectId);
  const [hints, setHints] = useState<HintFormValues>({ ...EMPTY_HINTS });
  const [errors, setErrors] = useState<TaskFormErrors & { project_id?: string }>({});
  const [formError, setFormError] = useState<string | null>(null);
  const formRef = useRef<HTMLFormElement>(null);

  const shownTitle = titleEdited ? title : titleFromRequest(request);
  const setHint = (key: keyof HintFormValues) => (value: string) =>
    setHints((h) => ({ ...h, [key]: value }));
  const length = request.trim().length;
  const pending = create.isPending;

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    setFormError(null);
    const values = {
      title: shownTitle.trim(),
      objective: request,
      description: notes,
      projectId: project,
      hints,
    };
    const found = validateTaskForm(values);
    const planned = mode === "schedule" ? scheduleFromChoice(schedule) : null;
    setErrors(found);
    setScheduleErrors(planned?.errors ?? {});
    const advancedError = Object.keys(found).some((k) => k !== "objective");
    if (advancedError) setAdvancedOpen(true);
    if (Object.keys(found).length || (planned && !planned.value)) return;
    try {
      const task = await create.mutateAsync(toTaskInput(values));
      const query = planned?.value ? `plan=1&${scheduleParams(planned.value)}` : "plan=1";
      router.push(`/research/${task.id}?${query}`);
    } catch (error) {
      if (error instanceof ApiError && error.fieldErrors.length) {
        setErrors(error.fieldMessages());
        setAdvancedOpen(true);
      } else setFormError(errorMessage(error));
    }
  }

  function onPromptKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      formRef.current?.requestSubmit();
    }
  }

  return (
    <div ref={scope} className="mx-auto max-w-3xl space-y-6 pt-4 sm:pt-10">
      <div className="space-y-2 text-center" data-animate>
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
          What do you want to research?
        </h1>
        <p className="text-sm text-muted-foreground">
          PARE drafts a plan for you to check. Nothing runs until you approve it.
        </p>
      </div>

      <form ref={formRef} onSubmit={submit} noValidate className="space-y-4">
        <div data-animate className="halo-focus rounded-2xl border bg-card shadow-card">
          <label htmlFor="research-request" className="sr-only">
            Research request
          </label>
          <textarea
            id="research-request"
            rows={4}
            autoFocus
            value={request}
            onChange={(e) => setRequest(e.target.value)}
            onKeyDown={onPromptKeyDown}
            maxLength={TASK_LIMITS.objectiveMax}
            placeholder="Describe what to find, which details to collect and how sure you need to be…"
            aria-invalid={!!errors.objective}
            aria-describedby={errors.objective ? "research-request-error" : "research-request-hint"}
            className="block max-h-[50vh] min-h-28 w-full resize-y rounded-t-2xl bg-transparent px-5 pt-4 pb-2 text-[15px] leading-relaxed outline-none placeholder:text-muted-foreground/70"
          />
          <div className="flex flex-wrap items-center gap-3 px-3 pt-1 pb-3">
            <Segmented<RunMode>
              label="When to run"
              size="sm"
              value={mode}
              onChange={setMode}
              options={[
                { value: "once", label: "Run once" },
                { value: "schedule", label: "On a schedule" },
              ]}
            />
            <span id="research-request-hint" className="ml-auto text-xs text-muted-foreground tabular-nums">
              <span className="hidden sm:inline">Ctrl + Enter to send · </span>
              {length}/{TASK_LIMITS.objectiveMax}
            </span>
            <Button
              type="submit"
              size="icon"
              className="rounded-full"
              disabled={pending || !length}
              aria-label="Create research plan"
            >
              {pending ? <Loader2 className="animate-spin" /> : <ArrowUp />}
            </Button>
          </div>
        </div>
        {errors.objective ? (
          <p id="research-request-error" role="alert" className="px-1 text-sm text-destructive">
            {errors.objective}
          </p>
        ) : null}

        {mode === "schedule" ? (
          <div data-animate className="rounded-2xl border bg-card p-4 shadow-card">
            <p className="mb-3 text-[13px] text-muted-foreground">
              After you approve the plan, PARE runs it now and then on this schedule.
            </p>
            <SchedulePicker value={schedule} onChange={setSchedule} errors={scheduleErrors} idPrefix="new-schedule" />
          </div>
        ) : null}

        {!request.trim() ? (
          <ul data-animate className="flex flex-wrap justify-center gap-2" aria-label="Examples">
            {EXAMPLES.map((example) => (
              <li key={example}>
                <button
                  type="button"
                  onClick={() => setRequest(example)}
                  className="rounded-full border bg-card px-3 py-1.5 text-left text-xs text-muted-foreground transition-colors hover:border-ring/40 hover:text-foreground"
                >
                  {example}
                </button>
              </li>
            ))}
          </ul>
        ) : null}

        <details
          data-animate
          className="group rounded-2xl border bg-card shadow-card"
          open={advancedOpen}
          onToggle={(e) => setAdvancedOpen((e.currentTarget as HTMLDetailsElement).open)}
        >
          <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-4 py-3 text-sm font-medium">
            <span>
              Advanced options{" "}
              <span className="font-normal text-muted-foreground">
                (title, project, notes, planning hints)
              </span>
            </span>
            <ChevronDown
              className="size-4 text-muted-foreground transition-transform group-open:rotate-180"
              aria-hidden
            />
          </summary>
          <div className="space-y-4 border-t px-4 py-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="title" label="Title" error={errors.title} hint="Filled in from your request.">
                <Input
                  id="title"
                  value={shownTitle}
                  maxLength={TASK_LIMITS.titleMax}
                  aria-invalid={!!errors.title}
                  onChange={(e) => {
                    setTitleEdited(true);
                    setTitle(e.target.value);
                  }}
                />
              </Field>
              <Field
                id="project"
                label="Project"
                error={errors.project_id}
                hint={projects.isError ? "Projects could not be loaded." : "Optional."}
              >
                <NativeSelect
                  id="project"
                  value={project}
                  onChange={(e) => setProject(e.target.value)}
                  disabled={projects.isPending}
                >
                  <option value="">No project</option>
                  {projects.data?.items.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
            </div>
            <Field id="description" label="Notes" error={errors.description} hint="Optional. Context for yourself.">
              <Textarea id="description" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
            </Field>
            <HintFields hints={hints} setHint={setHint} errors={errors} />
          </div>
        </details>

        {formError ? (
          <p role="alert" className="px-1 text-sm text-destructive">
            {formError}
          </p>
        ) : null}
      </form>
    </div>
  );
}
