"use client";

import React, { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/components/auth/AuthProvider";
import { LoadingState } from "@/components/ui/StatusStates";

export function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { status } = useAuth();

  useEffect(() => {
    if (status === "unauthenticated") {
      router.replace("/login");
    }
  }, [status, router]);

  if (status === "loading") {
    return (
      <main className="min-h-screen flex items-center justify-center bg-[var(--campus-canvas)] p-6">
        <LoadingState label="Verifying CampusOS authentication session..." />
      </main>
    );
  }

  if (status === "unauthenticated") {
    return (
      <main className="min-h-screen flex items-center justify-center bg-[var(--campus-canvas)] p-6">
        <LoadingState label="Redirecting to CampusOS sign-in..." />
      </main>
    );
  }

  return <>{children}</>;
}
