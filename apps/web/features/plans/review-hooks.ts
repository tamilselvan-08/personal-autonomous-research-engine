"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, queryKeys } from "@/lib/api";
import type { PlanEdit, PlanStatus } from "@/types/api";

/** The review bundle for one plan version. Reading never changes the plan. */
export function usePlanReview(planId: string) {
  return useQuery({ queryKey: queryKeys.review(planId), queryFn: () => api.review.get(planId) });
}

export function usePlanVersionList(planId: string) {
  return useQuery({
    queryKey: queryKeys.planVersions(planId),
    queryFn: () => api.review.versions(planId),
  });
}

export function usePlanCompare(planId: string | null, against: string | null) {
  return useQuery({
    queryKey: queryKeys.compare(planId ?? "-", against ?? "-"),
    queryFn: () => api.review.compare(planId as string, against as string),
    enabled: !!planId && !!against && planId !== against,
  });
}

export function useApprovalHistory(planId: string) {
  return useQuery({
    queryKey: queryKeys.approvalHistory(planId),
    queryFn: () => api.review.approvalHistory(planId),
  });
}

export function useReviewHistory(planId: string) {
  return useQuery({
    queryKey: queryKeys.reviewHistory(planId),
    queryFn: () => api.review.reviewHistory(planId),
  });
}

function useRefreshAll(taskId: string) {
  const qc = useQueryClient();
  return () => {
    // Statuses of the task, every version and the approval records can all change.
    void qc.invalidateQueries({ queryKey: ["plans"] });
    void qc.invalidateQueries({ queryKey: queryKeys.task(taskId) });
    void qc.invalidateQueries({ queryKey: queryKeys.plans(taskId) });
    void qc.invalidateQueries({ queryKey: queryKeys.tasks });
  };
}

export function useReviewDecision(planId: string, taskId: string) {
  const refresh = useRefreshAll(taskId);
  return useMutation({
    mutationFn: (body: {
      action: "start_review" | "request_changes" | "reject";
      expected_status: PlanStatus;
      comment?: string | null;
    }) => api.review.decide(planId, body),
    onSettled: refresh,
  });
}

export function useSavePlanEdit(planId: string, taskId: string) {
  const refresh = useRefreshAll(taskId);
  return useMutation({
    mutationFn: (body: { base_content_hash: string; plan: PlanEdit; change_summary?: string | null }) =>
      api.review.save(planId, body),
    onSettled: refresh,
  });
}

export function useApprovePlan(planId: string, taskId: string) {
  const refresh = useRefreshAll(taskId);
  return useMutation({
    mutationFn: (body: { plan_version: number; content_hash: string; comment?: string | null }) =>
      api.review.approve(planId, { ...body, confirm: true }),
    onSettled: refresh,
  });
}

export function useRevokeApproval(planId: string, taskId: string) {
  const refresh = useRefreshAll(taskId);
  return useMutation({
    mutationFn: (body: { approval_id: string; reason?: string | null }) =>
      api.review.revoke(planId, { ...body, confirm: true }),
    onSettled: refresh,
  });
}
