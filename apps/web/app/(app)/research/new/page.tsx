"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { NewResearch } from "@/features/tasks/new-research";

function NewResearchFromParams() {
  const params = useSearchParams();
  return <NewResearch projectId={params.get("project") ?? ""} />;
}

export default function NewTaskPage() {
  return (
    <Suspense>
      <NewResearchFromParams />
    </Suspense>
  );
}
