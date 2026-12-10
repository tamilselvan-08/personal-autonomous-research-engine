"use client";

import { Square } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { useCancelRun } from "@/features/runs/hooks";
import { ApiError, errorMessage } from "@/lib/api-client";

function cancelError(error: unknown): string {
  if (error instanceof ApiError && error.code === "RUN_NOT_CANCELLABLE")
    return "This run already finished, so there is nothing to cancel.";
  return errorMessage(error);
}

/** "Cancel run" with a confirmation, for a queued or running run. */
export function CancelRunButton({
  runId,
  taskId,
  scheduled,
}: {
  runId: string;
  taskId: string;
  scheduled: boolean;
}) {
  const [open, setOpen] = useState(false);
  const cancel = useCancelRun(runId, taskId);
  return (
    <>
      <Button
        variant="outline"
        className="border-destructive/40 text-destructive hover:bg-destructive/10"
        onClick={() => setOpen(true)}
      >
        <Square /> Cancel run
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={(next) => {
          if (!next) cancel.reset();
          setOpen(next);
        }}
        title="Cancel this run?"
        description={
          "The run stops now. Pages already read are kept; no report is written." +
          (scheduled ? " The task's schedule keeps running; stop it on the task page." : "")
        }
        confirmLabel="Cancel run"
        pendingLabel="Cancelling…"
        destructive
        pending={cancel.isPending}
        error={cancel.isError ? cancelError(cancel.error) : null}
        onConfirm={() =>
          cancel.mutate(undefined, {
            onSuccess: () => {
              toast.success("Run cancelled");
              setOpen(false);
            },
          })
        }
      />
    </>
  );
}
