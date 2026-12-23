"use client";

import { ErrorState } from "@/components/ui/StatusStates";

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="min-h-screen flex items-center justify-center p-6 bg-[var(--campus-canvas)]">
      <div className="max-w-md w-full">
        <ErrorState
          title="CampusOS Application Error"
          detail={error.message || "An unexpected client error occurred."}
          onRetry={reset}
        />
      </div>
    </main>
  );
}
