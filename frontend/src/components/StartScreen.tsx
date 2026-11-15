import React from "react";
import { Download, FileText, Library, Lightbulb, ListChecks, Wrench } from "lucide-react";
import type { LibraryTab } from "./ModelSelector";

interface StartScreenProps {
  modelName?: string | null;
  agentEnabled: boolean;
  onQuickPrompt: (text: string) => void;
  onEnableAgent: () => void;
  onOpenLibrary: (tab: LibraryTab) => void;
}

const QUICK_ACTIONS = [
  { label: "Summarize a file", icon: FileText, prompt: "Summarize the files in my workspace folder." },
  { label: "Brainstorm", icon: Lightbulb, prompt: "Help me brainstorm ideas for " },
  { label: "Make a plan", icon: ListChecks, prompt: "Make a step-by-step plan for " },
];

const chipCls =
  "h-8 px-3 flex items-center gap-2 rounded-lg border border-line text-[13px] text-muted hover:text-fg hover:bg-raised transition-colors";

const linkCls = "flex items-center gap-1.5 text-[13px] text-muted hover:text-fg transition-colors disabled:cursor-default disabled:hover:text-muted";

/** Empty chat: a greeting, a few starting points, and quiet links to the model library and agent mode. */
export const StartScreen: React.FC<StartScreenProps> = ({
  modelName,
  agentEnabled,
  onQuickPrompt,
  onEnableAgent,
  onOpenLibrary,
}) => {
  return (
    <div className="flex-1 min-h-0 overflow-y-auto">
      <div className="min-h-full max-w-2xl mx-auto px-6 py-10 flex flex-col justify-center">
        <h1 className="text-3xl font-medium tracking-tight text-fg text-center">What are we working on today?</h1>
        <p className="mt-3 text-sm text-muted text-center leading-relaxed">
          {modelName ? (
            <>
              Running locally on <span className="text-fg">{modelName.replace(/\.gguf$/i, "")}</span>. Nothing leaves this PC.
            </>
          ) : (
            "Pick a model in the bar above and press Load. Everything stays on this PC."
          )}
        </p>

        <div className="mt-8 flex flex-wrap items-center justify-center gap-2">
          {QUICK_ACTIONS.map(({ label, icon: Icon, prompt }) => (
            <button key={label} type="button" onClick={() => onQuickPrompt(prompt)} className={chipCls}>
              <Icon className="w-3.5 h-3.5 text-subtle" />
              <span>{label}</span>
            </button>
          ))}
        </div>

        <div className="mt-10 pt-5 border-t border-line-soft flex flex-wrap items-center justify-center gap-x-6 gap-y-2">
          <button type="button" onClick={onEnableAgent} disabled={agentEnabled} className={linkCls}>
            <Wrench className="w-3.5 h-3.5" />
            {agentEnabled ? "Agent mode is on" : "Turn on agent mode"}
          </button>
          <button type="button" onClick={() => onOpenLibrary("LOCAL")} className={linkCls}>
            <Library className="w-3.5 h-3.5" />
            Model library
          </button>
          <button type="button" onClick={() => onOpenLibrary("HF")} className={linkCls}>
            <Download className="w-3.5 h-3.5" />
            Get models
          </button>
        </div>
      </div>
    </div>
  );
};
