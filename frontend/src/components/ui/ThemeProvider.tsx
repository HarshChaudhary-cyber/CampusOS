"use client";

import React, { createContext, useContext, useEffect, useState } from "react";
import { ThemeAppearance } from "@/types/desktop";

interface ThemeContextValue {
  appearance: ThemeAppearance;
  resolvedTheme: "light" | "dark";
  reducedMotion: boolean;
  setAppearance: (mode: ThemeAppearance) => void;
  toggleLightDark: () => void;
  setReducedMotion: (enabled: boolean) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [appearance, setAppearance] = useState<ThemeAppearance>("light");
  const [systemPrefersDark, setSystemPrefersDark] = useState(false);
  const [reducedMotion, setReducedMotion] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    setSystemPrefersDark(media.matches);

    const listener = (event: MediaQueryListEvent) => setSystemPrefersDark(event.matches);
    media.addEventListener("change", listener);
    return () => media.removeEventListener("change", listener);
  }, []);

  const resolvedTheme: "light" | "dark" =
    appearance === "auto" ? (systemPrefersDark ? "dark" : "light") : appearance;

  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", resolvedTheme === "dark");
    root.classList.toggle("reduce-motion", reducedMotion);
  }, [resolvedTheme, reducedMotion]);

  const toggleLightDark = () => {
    setAppearance((prev) => {
      if (prev === "dark") return "light";
      if (prev === "light") return "dark";
      return systemPrefersDark ? "light" : "dark";
    });
  };

  return (
    <ThemeContext.Provider
      value={{
        appearance,
        resolvedTheme,
        reducedMotion,
        setAppearance,
        toggleLightDark,
        setReducedMotion,
      }}
    >
      {children}
    </ThemeContext.Provider>
  );
}

export function useCampusTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) {
    throw new Error("useCampusTheme must be used within ThemeProvider");
  }
  return ctx;
}
