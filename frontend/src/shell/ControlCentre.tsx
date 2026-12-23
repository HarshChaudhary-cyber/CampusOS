"use client";

import React from "react";
import { Moon, Sun, Sparkles, RotateCcw, X } from "lucide-react";
import { useCampusTheme } from "@/components/ui/ThemeProvider";

interface ControlCentreProps {
  open: boolean;
  onClose: () => void;
  onResetWorkspace: () => void;
}

export function ControlCentre({
  open,
  onClose,
  onResetWorkspace,
}: ControlCentreProps) {
  const {
    resolvedTheme,
    reducedMotion,
    toggleLightDark,
    setReducedMotion,
  } = useCampusTheme();

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 bg-black/20 flex justify-end items-start pt-12 pr-3"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Control Centre"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-80 rounded-2xl border border-[var(--campus-border)] bg-[var(--campus-surface)] text-[var(--campus-text)] shadow-2xl p-4 space-y-3"
      >
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold">Control Centre</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Control Centre"
            className="p-1 rounded hover:bg-slate-500/15 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <button
          type="button"
          onClick={toggleLightDark}
          className="w-full flex items-center justify-between p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] cursor-pointer"
        >
          <span className="flex items-center gap-2 text-xs font-medium">
            {resolvedTheme === "dark" ? (
              <Moon className="w-4 h-4 text-[#8264E8]" aria-hidden="true" />
            ) : (
              <Sun className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            )}
            Theme Appearance
          </span>
          <span className="text-xs font-bold text-[#2864E8]">
            {resolvedTheme === "dark" ? "Dark" : "Light"}
          </span>
        </button>

        <button
          type="button"
          onClick={() => setReducedMotion(!reducedMotion)}
          aria-pressed={reducedMotion}
          className="w-full flex items-center justify-between p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] cursor-pointer"
        >
          <span className="flex items-center gap-2 text-xs font-medium">
            <Sparkles className="w-4 h-4 text-[#8264E8]" aria-hidden="true" />
            Reduced Motion
          </span>
          <span className="text-xs font-bold">{reducedMotion ? "On" : "Off"}</span>
        </button>

        <button
          type="button"
          onClick={() => {
            onResetWorkspace();
            onClose();
          }}
          className="w-full flex items-center justify-center gap-1.5 p-2.5 rounded-xl border border-[var(--campus-border)] hover:bg-slate-500/10 text-xs font-semibold cursor-pointer"
        >
          <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
          Reset Workspace Windows
        </button>
      </div>
    </div>
  );
}
