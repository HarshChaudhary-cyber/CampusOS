"use client";

import React from "react";
import { Minus, Maximize2, Square, X, PanelLeft, PanelRight } from "lucide-react";
import { DesktopWindow, WindowSnap } from "@/types/desktop";
import { ModuleIcon } from "@/shell/Dock";

interface WindowHostProps {
  win: DesktopWindow;
  isActive: boolean;
  indexOffset: number;
  onFocus: (id: string) => void;
  onMinimize: (id: string) => void;
  onToggleMaximize: (id: string) => void;
  onSnap: (id: string, snap: WindowSnap) => void;
  onClose: (id: string) => void;
  children: React.ReactNode;
}

export function WindowHost({
  win,
  isActive,
  indexOffset,
  onFocus,
  onMinimize,
  onToggleMaximize,
  onSnap,
  onClose,
  children,
}: WindowHostProps) {
  if (win.minimized) return null;

  let style: React.CSSProperties;
  if (win.snap === "maximized") {
    style = { top: 8, left: 8, right: 8, bottom: 72 };
  } else if (win.snap === "left") {
    style = { top: 8, left: 8, bottom: 72, width: "calc(50% - 12px)" };
  } else if (win.snap === "right") {
    style = { top: 8, right: 8, bottom: 72, width: "calc(50% - 12px)" };
  } else {
    style = {
      top: 24 + (indexOffset % 3) * 24,
      left: 36 + (indexOffset % 3) * 28,
      width: "min(760px, calc(100vw - 48px))",
      height: "min(520px, calc(100vh - 140px))",
    };
  }

  return (
    <section
      aria-label={`${win.title} window`}
      style={{ ...style, zIndex: win.zIndex }}
      onMouseDown={() => onFocus(win.id)}
      className={`absolute flex flex-col rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] text-[var(--campus-text)] shadow-2xl overflow-hidden ${
        isActive ? "ring-2 ring-[#2864E8]/80" : "opacity-95"
      }`}
    >
      <div className="h-10 px-3 bg-[var(--campus-canvas)] border-b border-[var(--campus-border)] flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <ModuleIcon moduleId={win.moduleId} className="w-4 h-4 text-[#2864E8] shrink-0" />
          <h2 className="text-xs font-bold truncate">{win.title}</h2>
          <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-500/15 text-[var(--campus-muted)]">
            {win.workspace}
          </span>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={() => onSnap(win.id, win.snap === "left" ? "none" : "left")}
            aria-label={`Snap ${win.title} left`}
            className="p-1 rounded hover:bg-[#2864E8]/15 text-[var(--campus-muted)] hover:text-[#2864E8] cursor-pointer"
          >
            <PanelLeft className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={() => onSnap(win.id, win.snap === "right" ? "none" : "right")}
            aria-label={`Snap ${win.title} right`}
            className="p-1 rounded hover:bg-[#2864E8]/15 text-[var(--campus-muted)] hover:text-[#2864E8] cursor-pointer"
          >
            <PanelRight className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={() => onMinimize(win.id)}
            aria-label={`Minimize ${win.title}`}
            className="p-1 rounded hover:bg-slate-500/15 text-[var(--campus-muted)] cursor-pointer"
          >
            <Minus className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={() => onToggleMaximize(win.id)}
            aria-label={win.snap === "maximized" ? `Restore ${win.title}` : `Maximize ${win.title}`}
            className="p-1 rounded hover:bg-slate-500/15 text-[var(--campus-muted)] cursor-pointer"
          >
            {win.snap === "maximized" ? (
              <Square className="w-3.5 h-3.5" aria-hidden="true" />
            ) : (
              <Maximize2 className="w-3.5 h-3.5" aria-hidden="true" />
            )}
          </button>
          <button
            type="button"
            onClick={() => onClose(win.id)}
            aria-label={`Close ${win.title}`}
            className="p-1 rounded hover:bg-rose-500/15 text-[var(--campus-muted)] hover:text-rose-500 cursor-pointer"
          >
            <X className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-auto p-4">{children}</div>
    </section>
  );
}
