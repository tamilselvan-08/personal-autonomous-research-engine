"use client";

import { useParams, useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { RunView } from "@/features/runs/run-view";

function Run() {
  const { id, runId } = useParams<{ id: string; runId: string }>();
  const search = useSearchParams();
  // Keyed by run so the live stream and its state start fresh for each run.
  return (
    <RunView
      key={runId}
      taskId={id}
      runId={runId}
      initialTab={search.get("tab")}
      initialSource={search.get("source")}
    />
  );
}

export default function RunPage() {
  return (
    <Suspense>
      <Run />
    </Suspense>
  );
}
