"use client";

import { FolderInput } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, NativeSelect } from "@/components/ui/input";
import { useProjectOptions } from "@/features/projects/hooks";
import { useMoveTask } from "@/features/tasks/hooks";
import { errorMessage } from "@/lib/api-client";

export interface MovableTask {
  id: string;
  title: string;
  project_id: string | null;
}

const NONE = "";

/** Choose the project a task belongs to. Works in every status: filing a task never changes
 * its request or plan. */
export function MoveTaskDialog({
  task,
  open,
  onOpenChange,
}: {
  task: MovableTask;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const projects = useProjectOptions();
  const move = useMoveTask();
  const [choice, setChoice] = useState(task.project_id ?? NONE);
  const items = projects.data?.items ?? [];

  const save = () => {
    const projectId = choice === NONE ? null : choice;
    move.mutate(
      { id: task.id, projectId },
      {
        onSuccess: () => {
          const name = items.find((p) => p.id === projectId)?.name;
          toast.success(name ? `Moved to ${name}` : "Removed from its project");
          onOpenChange(false);
        },
      },
    );
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (next) setChoice(task.project_id ?? NONE);
        move.reset();
        onOpenChange(next);
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Move to project</DialogTitle>
          <DialogDescription className="truncate">{task.title}</DialogDescription>
        </DialogHeader>
        {projects.isSuccess && items.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            You have no projects yet.{" "}
            <Link href="/projects" className="underline underline-offset-2">
              Create one
            </Link>{" "}
            first.
          </p>
        ) : (
          <Field id="move-project" label="Project">
            <NativeSelect
              id="move-project"
              value={choice}
              onChange={(e) => setChoice(e.target.value)}
              disabled={projects.isPending}
            >
              <option value={NONE}>No project</option>
              {items.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </NativeSelect>
          </Field>
        )}
        {move.isError ? (
          <p role="alert" className="text-sm text-destructive">
            {errorMessage(move.error)}
          </p>
        ) : null}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            onClick={save}
            disabled={move.isPending || choice === (task.project_id ?? NONE)}
          >
            <FolderInput /> {move.isPending ? "Moving…" : "Move"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
