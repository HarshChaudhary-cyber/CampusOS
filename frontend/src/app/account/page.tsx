"use client";

import React from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { ProtectedRoute } from "@/components/auth/ProtectedRoute";
import { AccountSecurityApp } from "@/apps/AccountSecurityApp";

export default function AccountRoutePage() {
  return (
    <ProtectedRoute>
      <main className="min-h-screen bg-[var(--campus-canvas)] text-[var(--campus-text)] p-6 sm:p-10">
        <div className="max-w-3xl mx-auto space-y-5">
          <div className="flex items-center justify-between">
            <Link
              href="/"
              className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#2864E8] hover:underline"
            >
              <ArrowLeft className="w-3.5 h-3.5" aria-hidden="true" />
              Return to CampusOS Desktop
            </Link>
            <span className="text-xs px-2.5 py-1 rounded-full bg-[#2864E8]/10 text-[#2864E8] font-medium">
              Authenticated Account & Sessions
            </span>
          </div>

          <header className="space-y-1">
            <h1 className="text-2xl font-bold tracking-tight">Account & Security</h1>
            <p className="text-xs text-[var(--campus-muted)]">
              Manage your CampusOS global identity, password credentials, and active server-side
              sessions.
            </p>
          </header>

          <AccountSecurityApp />
        </div>
      </main>
    </ProtectedRoute>
  );
}
