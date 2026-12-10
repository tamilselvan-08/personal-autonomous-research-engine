"use client";

import {
  ChevronRight,
  Folder,
  FolderInput,
  FolderOpen,
  MoreHorizontal,
  Pencil,
  Plus,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { toast } from "sonner";
import { useEffect, useState, type ReactNode } from "react";

import { NAV_SECTIONS, isActive } from "@/components/layout/nav";
import { RenameDialog } from "@/components/rename-dialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { DeleteProjectDialog } from "@/features/projects/project-dialogs";
import { useProjectOptions, useRenameProject } from "@/features/projects/hooks";
import { DeleteTaskDialog } from "@/features/tasks/delete-task-dialog";
import { useRenameTask, useTaskList } from "@/features/tasks/hooks";
import { MoveTaskDialog } from "@/features/tasks/move-task-dialog";
import { STATUS_META } from "@/lib/status";
import { errorMessage } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import type { Project, ResearchTask, TaskStatus } from "@/types/api";

export const RECENT_LIMIT = 20;
export const PROJECT_TASK_LIMIT = 8;
const STORAGE_KEY = "pare.sidebar.open";

/** Which collapsible groups are open, kept in localStorage (read after mount to keep the
 * server and client renders identical). */
function useOpenGroups(defaults: Record<string, boolean>) {
  const [open, setOpen] = useState<Record<string, boolean>>(defaults);
  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as Record<
        string,
        boolean
      >;
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setOpen((current) => ({ ...current, ...saved }));
    } catch {
      // Ignore a corrupt or unavailable store.
    }
  }, []);
  const toggle = (key: string, fallback: boolean) =>
    setOpen((current) => {
      const next = { ...current, [key]: !(current[key] ?? fallback) };
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      } catch {
        // Storage may be full or blocked; the state still works for this visit.
      }
      return next;
    });
  return { open, toggle };
}

function GroupHeader({
  label,
  open,
  onToggle,
  controls,
  icon,
  className,
}: {
  label: string;
  open: boolean;
  onToggle: () => void;
  controls: string;
  icon?: ReactNode;
  className?: string;
}) {
  return (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={controls}
      onClick={onToggle}
      className={cn(
        "flex w-full items-center gap-1.5 rounded-md px-2 py-1 text-left transition-colors hover:bg-muted",
        className,
      )}
    >
      <ChevronRight
        className={cn(
          "size-3.5 shrink-0 text-muted-foreground transition-transform",
          open && "rotate-90",
        )}
        aria-hidden
      />
      {icon}
      <span className="min-w-0 flex-1 truncate">{label}</span>
    </button>
  );
}

const BUSY = new Set<TaskStatus>(["planning", "queued", "running"]);

function StatusDot({ status }: { status: TaskStatus }) {
  return (
    <span
      aria-hidden
      className={cn(
        "size-1.5 shrink-0 rounded-full",
        BUSY.has(status)
          ? "animate-pulse bg-foreground"
          : status === "completed"
            ? "bg-foreground"
            : status === "failed"
              ? "bg-destructive"
              : "ring-1 ring-muted-foreground/60",
      )}
    />
  );
}

type TaskAction = { kind: "rename" | "move" | "delete"; task: ResearchTask };
type ProjectAction = { kind: "rename" | "delete"; project: Project };

const menuButton =
  "absolute top-1/2 right-1 flex size-6 -translate-y-1/2 items-center justify-center rounded text-muted-foreground opacity-0 transition-opacity group-hover/item:opacity-100 hover:bg-background hover:text-foreground focus-visible:opacity-100 data-[state=open]:opacity-100";

function TaskItem({
  task,
  active,
  onNavigate,
  onAction,
}: {
  task: ResearchTask;
  active: boolean;
  onNavigate?: () => void;
  onAction: (action: TaskAction) => void;
}) {
  return (
    <li className="group/item relative">
      <Link
        href={`/research/${task.id}`}
        onClick={onNavigate}
        title={task.title}
        aria-current={active ? "page" : undefined}
        className={cn(
          "flex items-center gap-2 rounded-md py-1.5 pr-8 pl-2 text-[13px] transition-colors",
          active
            ? "bg-card font-medium text-foreground shadow-xs ring-1 ring-border"
            : "text-muted-foreground hover:bg-muted hover:text-foreground",
        )}
      >
        <StatusDot status={task.status} />
        <span className="min-w-0 flex-1 truncate">{task.title}</span>
        <span className="sr-only">({STATUS_META[task.status].label})</span>
      </Link>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button type="button" aria-label={`Options for ${task.title}`} className={menuButton}>
            <MoreHorizontal className="size-3.5" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          <DropdownMenuItem onSelect={() => onAction({ kind: "rename", task })}>
            <Pencil /> Rename…
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => onAction({ kind: "move", task })}>
            <FolderInput /> Move to project…
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            className="text-destructive focus:text-destructive"
            disabled={!task.is_deletable}
            onSelect={() => onAction({ kind: "delete", task })}
          >
            <Trash2 /> Delete…
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </li>
  );
}

function ProjectGroup({
  project,
  tasks,
  open,
  onToggle,
  activeId,
  onNavigate,
  onAction,
  onProjectAction,
}: {
  project: Project;
  tasks: ResearchTask[];
  open: boolean;
  onToggle: () => void;
  activeId: string | null;
  onNavigate?: () => void;
  onAction: (action: TaskAction) => void;
  onProjectAction: (action: ProjectAction) => void;
}) {
  const id = `sidebar-project-${project.id}`;
  const Icon = open ? FolderOpen : Folder;
  return (
    <li>
      <div className="group/item relative">
        <GroupHeader
          label={project.name}
          open={open}
          onToggle={onToggle}
          controls={id}
          className="pr-8 text-[13px]"
          icon={<Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />}
        />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label={`Options for project ${project.name}`}
              className={menuButton}
            >
              <MoreHorizontal className="size-3.5" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            <DropdownMenuItem onSelect={() => onProjectAction({ kind: "rename", project })}>
              <Pencil /> Rename…
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              className="text-destructive focus:text-destructive"
              onSelect={() => onProjectAction({ kind: "delete", project })}
            >
              <Trash2 /> Delete…
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      {open ? (
        <ul id={id} className="mt-0.5 ml-3 space-y-0.5 border-l pl-2">
          {tasks.length === 0 ? (
            <li className="px-2 py-1 text-xs text-muted-foreground">No research yet</li>
          ) : (
            tasks
              .slice(0, PROJECT_TASK_LIMIT)
              .map((t) => (
                <TaskItem
                  key={t.id}
                  task={t}
                  active={t.id === activeId}
                  onNavigate={onNavigate}
                  onAction={onAction}
                />
              ))
          )}
          {project.task_count > Math.min(tasks.length, PROJECT_TASK_LIMIT) ? (
            <li>
              <Link
                href={`/projects/${project.id}`}
                onClick={onNavigate}
                className="block rounded-md px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                View all {project.task_count}
              </Link>
            </li>
          ) : null}
        </ul>
      ) : null}
    </li>
  );
}

/**
 * The app's sidebar, Gemini/ChatGPT style: New Research first, then the user's projects with
 * their research, then recent research that isn't in a project, then the app's pages.
 */
export function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const tasks = useTaskList({ sort: "updated_desc", pageSize: 100 });
  const projects = useProjectOptions();
  const { open, toggle } = useOpenGroups({ projects: true, recent: true });
  const router = useRouter();
  const [taskAction, setTaskAction] = useState<TaskAction | null>(null);
  const [projectAction, setProjectAction] = useState<ProjectAction | null>(null);
  const renameTask = useRenameTask();
  const renameProject = useRenameProject();
  const closeTask = () => {
    renameTask.reset();
    setTaskAction(null);
  };
  const closeProject = () => {
    renameProject.reset();
    setProjectAction(null);
  };

  const activeId = /^\/research\/([^/]+)/.exec(pathname)?.[1] ?? null;
  const all = tasks.data?.items ?? [];
  const byProject = new Map<string, ResearchTask[]>();
  for (const t of all) {
    if (t.project_id) byProject.set(t.project_id, [...(byProject.get(t.project_id) ?? []), t]);
  }
  const recent = all.filter((t) => !t.project_id).slice(0, RECENT_LIMIT);
  const activeProject = all.find((t) => t.id === activeId)?.project_id ?? null;
  const projectOpen = (id: string) => open[`project:${id}`] ?? id === activeProject;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4">
      <Button asChild className="w-full justify-start rounded-full">
        <Link href="/research/new" onClick={onNavigate}>
          <Plus /> New Research
        </Link>
      </Button>

      <nav
        aria-label="Your research"
        className="-mx-1 min-h-0 flex-1 space-y-3 overflow-y-auto px-1"
      >
        <div className="space-y-0.5">
          <GroupHeader
            label="Projects"
            open={open.projects ?? true}
            onToggle={() => toggle("projects", true)}
            controls="sidebar-projects"
            className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground"
          />
          {(open.projects ?? true) ? (
            <ul id="sidebar-projects" className="space-y-0.5">
              {projects.data?.items.length ? (
                projects.data.items.map((p) => (
                  <ProjectGroup
                    key={p.id}
                    project={p}
                    tasks={byProject.get(p.id) ?? []}
                    open={projectOpen(p.id)}
                    onToggle={() => toggle(`project:${p.id}`, p.id === activeProject)}
                    activeId={activeId}
                    onNavigate={onNavigate}
                    onAction={setTaskAction}
                    onProjectAction={setProjectAction}
                  />
                ))
              ) : projects.isSuccess ? (
                <li className="px-2 py-1 text-xs text-muted-foreground">No projects yet</li>
              ) : null}
              <li>
                <Link
                  href="/projects"
                  onClick={onNavigate}
                  className="flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  <Plus className="size-3" aria-hidden /> New project
                </Link>
              </li>
            </ul>
          ) : null}
        </div>

        <div className="space-y-0.5">
          <GroupHeader
            label="Recent Research"
            open={open.recent ?? true}
            onToggle={() => toggle("recent", true)}
            controls="sidebar-recent"
            className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground"
          />
          {(open.recent ?? true) ? (
            <ul id="sidebar-recent" className="space-y-0.5">
              {recent.map((t) => (
                <TaskItem
                  key={t.id}
                  task={t}
                  active={t.id === activeId}
                  onNavigate={onNavigate}
                  onAction={setTaskAction}
                />
              ))}
              {tasks.isSuccess && recent.length === 0 ? (
                <li className="px-2 py-1 text-xs text-muted-foreground">Nothing here yet</li>
              ) : null}
            </ul>
          ) : null}
        </div>
      </nav>

      <nav aria-label="Main" className="space-y-0.5 border-t pt-3">
        {NAV_SECTIONS.flatMap((s) => s.items).map((item) => {
          const active = isActive(pathname, item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={onNavigate}
              aria-current={active ? "page" : undefined}
              className={cn(
                "flex items-center gap-2.5 rounded-md px-2 py-1 text-[13px] transition-colors",
                active
                  ? "bg-card font-medium text-foreground ring-1 ring-border"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
            >
              <item.icon className="size-3.5" aria-hidden />
              {item.label}
            </Link>
          );
        })}
      </nav>

      {taskAction?.kind === "move" ? (
        <MoveTaskDialog task={taskAction.task} open onOpenChange={(o) => !o && closeTask()} />
      ) : null}
      {taskAction?.kind === "rename" ? (
        <RenameDialog
          open
          onOpenChange={(o) => !o && closeTask()}
          title="Rename research"
          label="Title"
          initial={taskAction.task.title}
          maxLength={200}
          pending={renameTask.isPending}
          error={renameTask.isError ? errorMessage(renameTask.error) : null}
          onSave={(title) =>
            renameTask.mutate(
              { id: taskAction.task.id, title },
              {
                onSuccess: () => {
                  toast.success("Research renamed");
                  closeTask();
                },
              },
            )
          }
        />
      ) : null}
      <DeleteTaskDialog
        task={taskAction?.kind === "delete" ? taskAction.task : null}
        onOpenChange={(o) => !o && closeTask()}
        onDeleted={() => {
          if (taskAction?.task.id === activeId) router.push("/research");
        }}
      />
      {projectAction?.kind === "rename" ? (
        <RenameDialog
          open
          onOpenChange={(o) => !o && closeProject()}
          title="Rename project"
          label="Name"
          initial={projectAction.project.name}
          maxLength={120}
          pending={renameProject.isPending}
          error={renameProject.isError ? errorMessage(renameProject.error) : null}
          onSave={(name) =>
            renameProject.mutate(
              { id: projectAction.project.id, name },
              {
                onSuccess: () => {
                  toast.success("Project renamed");
                  closeProject();
                },
              },
            )
          }
        />
      ) : null}
      <DeleteProjectDialog
        project={projectAction?.kind === "delete" ? projectAction.project : null}
        onOpenChange={(o) => !o && closeProject()}
        onDeleted={() => {
          if (pathname.startsWith(`/projects/${projectAction?.project.id}`)) {
            router.push("/research");
          }
        }}
      />
    </div>
  );
}
