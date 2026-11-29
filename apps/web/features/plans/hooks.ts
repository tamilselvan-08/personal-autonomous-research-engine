"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, queryKeys } from "@/lib/api";
import type { ResearchPlan } from "@/types/api";

/** All plan versions of a task, newest first. Polls while a plan is being generated. */
export function usePlanVersions(taskId: string, generating: boolean) {
  return useQuery({
    queryKey: queryKeys.plans(taskId),
    queryFn: () => api.plans.list(taskId),
    refetchInterval: generating ? 4000 : false,
  });
}

export function usePlan(planId: string | null) {
  return useQuery({
    queryKey: queryKeys.plan(planId ?? "none"),
    queryFn: () => api.plans.get(planId as string),
    enabled: !!planId,
  });
}

function useAfterPlanChange(taskId: string) {
  const qc = useQueryClient();
  return {
    onSuccess: (plan: ResearchPlan) => {
      qc.setQueryData(queryKeys.plan(plan.id), plan);
    },
    onSettled: () => {
      // The task's status changes (planning → awaiting approval, or back on failure).
      void qc.invalidateQueries({ queryKey: queryKeys.task(taskId) });
      void qc.invalidateQueries({ queryKey: queryKeys.plans(taskId) });
      void qc.invalidateQueries({ queryKey: queryKeys.tasks });
    },
  };
}

export function useGeneratePlan(taskId: string) {
  return useMutation({
    mutationFn: (feedback?: string) => api.plans.generate(taskId, feedback),
    ...useAfterPlanChange(taskId),
  });
}

export function useRegeneratePlan(taskId: string) {
  return useMutation({
    mutationFn: ({ planId, feedback }: { planId: string; feedback?: string }) =>
      api.plans.regenerate(planId, feedback),
    ...useAfterPlanChange(taskId),
  });
}
