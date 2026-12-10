"use client";

import { ArrowUp, Info, Loader2, MessageSquareText } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent, type KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/misc";
import { useAskFollowUp, useReportMessages } from "@/features/runs/hooks";
import { ReportMarkdown } from "@/features/runs/report-markdown";
import { ApiError, errorMessage } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import type { ReportMessage } from "@/types/api";

export const QUESTION_MAX = 2000;

/** Error codes that mean the user has no model to answer with: send them to AI Providers. */
const MODEL_CODES = new Set(["ANSWER_MODEL_NOT_CONFIGURED", "ANSWER_PROVIDER_ERROR"]);

function Question({ text }: { text: string }) {
  return (
    <div className="flex justify-end">
      <p className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-muted px-4 py-2 text-sm">
        {text}
      </p>
    </div>
  );
}

function Answer({ message, onCite }: { message: ReportMessage; onCite: (id: string) => void }) {
  const unanswered = message.cited_numbers.length === 0;
  return (
    <div className="space-y-1.5">
      <ReportMarkdown
        content={message.content_markdown}
        citable={new Set(message.sources.map((s) => s.id))}
        onCite={onCite}
        className={cn(unanswered && "text-muted-foreground")}
      />
      {unanswered ? (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Info className="size-3.5" aria-hidden /> Not found in this run&apos;s sources.
        </p>
      ) : null}
    </div>
  );
}

/**
 * Follow-up questions about a completed report. Answers come only from this run's sources
 * and passed the Citation Guard on the server; their [Sn] citations open the source.
 */
export function ReportThread({ runId, onCite }: { runId: string; onCite: (id: string) => void }) {
  const messages = useReportMessages(runId, true);
  const ask = useAskFollowUp(runId);
  const [draft, setDraft] = useState("");
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const question = draft.trim();

  const send = () => {
    if (!question || ask.isPending) return;
    setPendingQuestion(question);
    ask.mutate(question, {
      onSuccess: () => setDraft(""),
      onSettled: () => setPendingQuestion(null),
    });
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    send();
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  };

  const error = ask.error;
  const needsModel = error instanceof ApiError && MODEL_CODES.has(error.code);

  return (
    <section aria-label="Follow-up questions" className="space-y-4 border-t pt-6">
      <h3 className="flex items-center gap-2 text-sm font-semibold">
        <MessageSquareText className="size-4" aria-hidden /> Ask about this report
      </h3>

      {messages.isPending ? (
        <Skeleton className="h-10 w-full" />
      ) : messages.isError ? (
        <p className="text-sm text-destructive">{errorMessage(messages.error)}</p>
      ) : (
        <ol className="space-y-5" aria-label="Conversation">
          {messages.data.map((m) => (
            <li key={m.id}>
              {m.role === "user" ? (
                <Question text={m.content_markdown} />
              ) : (
                <Answer message={m} onCite={onCite} />
              )}
            </li>
          ))}
          {pendingQuestion ? (
            <li aria-live="polite" className="space-y-3">
              <Question text={pendingQuestion} />
              <p className="flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="size-4 animate-spin" aria-hidden /> Reading the sources…
              </p>
            </li>
          ) : null}
        </ol>
      )}

      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(error)}{" "}
          {needsModel ? (
            <Link href="/ai-providers" className="underline underline-offset-2">
              Open AI Providers
            </Link>
          ) : null}
        </p>
      ) : null}

      <form onSubmit={submit} className="halo-focus rounded-2xl border bg-card shadow-card">
        <label htmlFor="follow-up" className="sr-only">
          Follow-up question
        </label>
        <textarea
          id="follow-up"
          rows={2}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
          maxLength={QUESTION_MAX}
          placeholder="Ask a follow-up question about this report…"
          className="block max-h-60 min-h-16 w-full resize-y rounded-t-2xl bg-transparent px-4 pt-3 text-sm leading-relaxed outline-none placeholder:text-muted-foreground/70"
        />
        <div className="flex items-center gap-3 px-3 pb-2">
          <span className="text-xs text-muted-foreground">
            Answers use only this run&apos;s sources ·{" "}
            <span className="tabular-nums">
              {draft.length}/{QUESTION_MAX}
            </span>
          </span>
          <Button
            type="submit"
            size="icon-sm"
            className="ml-auto rounded-full"
            disabled={!question || ask.isPending}
            aria-label="Send question"
          >
            {ask.isPending ? <Loader2 className="animate-spin" /> : <ArrowUp />}
          </Button>
        </div>
      </form>
    </section>
  );
}
