"use client";

import { useParams } from "next/navigation";

import { RunView } from "@/features/runs/run-view";

export default function RunPage() {
  const { id, runId } = useParams<{ id: string; runId: string }>();
  // Keyed by run so the live stream and its state start fresh for each run.
  return <RunView key={runId} taskId={id} runId={runId} />;
}
