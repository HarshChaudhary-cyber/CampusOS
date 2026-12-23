"use client";

import React, { useRef } from "react";
import {
  Minus,
  Square,
  Maximize2,
  X,
  PanelLeft,
  PanelRight,
} from "lucide-react";
import { SnapMode, ThemeMode, WindowInstance } from "@/components/shell/types";
import { AppIcon } from "@/components/shell/Dock";

interface WindowFrameProps {
  win: WindowInstance;
  isActive: boolean;
  theme: ThemeMode;
  onFocus: (id: string) => void;
  onMinimize: (id: string) => void;
  onToggleMaximize: (id: string) => void;
  onSnap: (id: string, snap: SnapMode) => void;
  onClose: (id: string) => void;
  onMove: (id: string, x: number, y: number) => void;
  children: React.ReactNode;
}

export function WindowFrame({
  win,
  isActive,
  theme,
  onFocus,
  onMinimize,
  onToggleMaximize,
  onSnap,
  onClose,
  onMove,
  children,
}: WindowFrameProps) {
  const dragOrigin = useRef<{ startX: number; startY: number; origX: number; origY: number } | null>(
    null
  );

  if (win.minimized) return null;

  const isDark = theme === "dark";

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    // Ignore drag when clicking window action buttons
    if ((e.target as HTMLElement).closest("button")) return;
    onFocus(win.id);
    if (win.snap !== "none") return;

    dragOrigin.current = {
      startX: e.clientX,
      startY: e.clientY,
      origX: win.position.x,
      origY: win.position.y,
    };
    const target = e.currentTarget;
    target.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragOrigin.current) return;
    const dx = e.clientX - dragOrigin.current.startX;
    const dy = e.clientY - dragOrigin.current.startY;
    onMove(
      win.id,
      Math.max(12, dragOrigin.current.origX + dx),
      Math.max(12, dragOrigin.current.origY + dy)
    );
  };

  const handlePointerUp = () => {
    dragOrigin.current = null;
  };

  let positionStyle: React.CSSProperties;
  if (win.snap === "maximized") {
    positionStyle = {
      top: 8,
      left: 8,
      right: 8,
      bottom: 72,
      width: "auto",
      height: "auto",
    };
  } else if (win.snap === "left") {
    positionStyle = {
      top: 8,
      left: 8,
      bottom: 72,
      width: "calc(50% - 12px)",
      height: "auto",
    };
  } else if (win.snap === "right") {
    positionStyle = {
      top: 8,
      right: 8,
      bottom: 72,
      width: "calc(50% - 12px)",
      height: "auto",
    };
  } else {
    positionStyle = {
      top: win.position.y,
      left: win.position.x,
      width: `min(${win.size.width}px, calc(100vw - 24px))`,
      height: `min(${win.size.height}px, calc(100vh - 140px))`,
    };
  }

  return (
    <section
      aria-label={`${win.title} window`}
      style={{ ...positionStyle, zIndex: win.zIndex }}
      onMouseDown={() => onFocus(win.id)}
      className={`absolute flex flex-col rounded-xl border shadow-2xl overflow-hidden transition-shadow ${
        isDark
          ? "bg-[#162038] border-white/15 text-slate-100"
          : "bg-white border-slate-200 text-[#10182B]"
      } ${isActive ? "ring-2 ring-[#2864E8]/80" : "opacity-95"}`}
    >
      {/* Title Bar */}
      <div
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onDoubleClick={() => onToggleMaximize(win.id)}
        className={`h-10 px-3 flex items-center justify-between gap-2 border-b select-none shrink-0 ${
          win.snap === "none" ? "cursor-move" : "cursor-default"
        } ${
          isDark
            ? isActive
              ? "bg-[#10182B] border-white/10"
              : "bg-[#131C31] border-white/10"
            : isActive
            ? "bg-[#F3F5FA] border-slate-200"
            : "bg-slate-50 border-slate-200"
        }`}
      >
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-[#2864E8]">
            <AppIcon appId={win.appId} className="w-4 h-4" />
          </span>
          <h2 className="text-xs font-semibold truncate">{win.title}</h2>
          <span
            className={`text-[10px] px-1.5 py-0.5 rounded font-medium ${
              isDark ? "bg-white/10 text-slate-300" : "bg-slate-200/80 text-slate-700"
            }`}
          >
            {win.workspace}
          </span>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={() => onSnap(win.id, win.snap === "left" ? "none" : "left")}
            className={`p-1 rounded hover:bg-[#2864E8]/15 cursor-pointer ${
              win.snap === "left" ? "text-[#2864E8] bg-[#2864E8]/10" : "text-slate-400 hover:text-[#2864E8]"
            }`}
            aria-label={`Snap ${win.title} to left half`}
            title="Snap Left (Two-Pane Split)"
          >
            <PanelLeft className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={() => onSnap(win.id, win.snap === "right" ? "none" : "right")}
            className={`p-1 rounded hover:bg-[#2864E8]/15 cursor-pointer ${
              win.snap === "right" ? "text-[#2864E8] bg-[#2864E8]/10" : "text-slate-400 hover:text-[#2864E8]"
            }`}
            aria-label={`Snap ${win.title} to right half`}
            title="Snap Right (Two-Pane Split)"
          >
            <PanelRight className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={() => onMinimize(win.id)}
            className="p-1 rounded hover:bg-slate-500/20 text-slate-400 hover:text-current cursor-pointer"
            aria-label={`Minimize ${win.title}`}
            title="Minimize"
          >
            <Minus className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={() => onToggleMaximize(win.id)}
            className="p-1 rounded hover:bg-slate-500/20 text-slate-400 hover:text-current cursor-pointer"
            aria-label={win.snap === "maximized" ? `Restore ${win.title}` : `Maximize ${win.title}`}
            title={win.snap === "maximized" ? "Restore" : "Maximize"}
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
            className="p-1 rounded hover:bg-rose-500/20 text-slate-400 hover:text-rose-500 cursor-pointer"
            aria-label={`Close ${win.title}`}
            title="Close"
          >
            <X className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Window Content */}
      <div className="flex-1 overflow-auto p-4">{children}</div>
    </section>
  );
}
