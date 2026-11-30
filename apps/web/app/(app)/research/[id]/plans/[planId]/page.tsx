"use client";

import { useParams } from "next/navigation";

import { PlanReviewScreen } from "@/features/plans/plan-review";

export default function PlanReviewPage() {
  const { id, planId } = useParams<{ id: string; planId: string }>();
  return <PlanReviewScreen taskId={id} planId={planId} />;
}
