"use client";

import { Braces, ChevronDown, Download, FileText, FileType, Hash, Loader2, Sheet } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { apiDownload, errorMessage, saveBlob } from "@/lib/api-client";

export type ExportFormat = "pdf" | "docx" | "csv" | "md" | "json";

export const EXPORT_FORMATS: { format: ExportFormat; label: string; hint: string; icon: typeof FileText }[] = [
  { format: "pdf", label: "PDF", hint: "To read or print", icon: FileText },
  { format: "docx", label: "Word (.docx)", hint: "To edit", icon: FileType },
  { format: "csv", label: "CSV", hint: "Verified values, for spreadsheets", icon: Sheet },
  { format: "md", label: "Markdown", hint: "The report as written", icon: Hash },
  { format: "json", label: "JSON", hint: "Report, sources and values", icon: Braces },
];

/** Download the run's report in one of five formats. The server names the file. */
export function ReportExportMenu({ runId }: { runId: string }) {
  const [busy, setBusy] = useState<ExportFormat | null>(null);

  async function download(format: ExportFormat) {
    setBusy(format);
    try {
      const { blob, filename } = await apiDownload(`/runs/${runId}/report/export`, { format });
      saveBlob(blob, filename ?? `pare-report.${format}`);
    } catch (error) {
      toast.error(`Couldn't export the report: ${errorMessage(error)}`);
    } finally {
      setBusy(null);
    }
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant="outline" className="rounded-full" disabled={busy !== null}>
          {busy ? <Loader2 className="animate-spin" /> : <Download />} Export
          <ChevronDown className="opacity-60" aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-60">
        <DropdownMenuLabel className="text-xs text-muted-foreground">Download report as</DropdownMenuLabel>
        <DropdownMenuSeparator />
        {EXPORT_FORMATS.map(({ format, label, hint, icon: Icon }) => (
          <DropdownMenuItem key={format} onSelect={() => void download(format)}>
            <Icon className="text-muted-foreground" aria-hidden />
            <span className="flex flex-col">
              <span>{label}</span>
              <span className="text-[11px] text-muted-foreground">{hint}</span>
            </span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
