"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { KeyRound, Lock, ShieldCheck, Sun, Moon, AlertCircle, UserPlus } from "lucide-react";
import { useAuth } from "@/components/auth/AuthProvider";
import { AuthApiError, loginUser, registerUser } from "@/lib/auth-client";
import { useCampusTheme } from "@/components/ui/ThemeProvider";

interface AuthScreenProps {
  mode: "login" | "register";
}

export function AuthScreen({ mode }: AuthScreenProps) {
  const router = useRouter();
  const { status, policy, authError, setAuthenticatedUser } = useAuth();
  const { resolvedTheme, toggleLightDark } = useCampusTheme();

  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (status === "authenticated") {
      router.replace("/");
    }
  }, [status, router]);

  const selfRegDisabled = mode === "register" && policy !== null && !policy.allow_self_registration;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);

    const trimmedEmail = email.trim();
    if (!trimmedEmail || !trimmedEmail.includes("@")) {
      setFormError("Please enter a valid email address.");
      return;
    }

    if (mode === "register") {
      if (fullName.trim().length < 2) {
        setFormError("Full name must be at least 2 characters.");
        return;
      }
      if (password.length < 12) {
        setFormError("Password must be at least 12 characters long.");
        return;
      }
      if (password !== confirmPassword) {
        setFormError("Password confirmation does not match.");
        return;
      }
    } else if (!password) {
      setFormError("Please enter your password.");
      return;
    }

    setSubmitting(true);
    try {
      const user =
        mode === "register"
          ? await registerUser({
              email: trimmedEmail,
              full_name: fullName.trim(),
              password,
            })
          : await loginUser({
              email: trimmedEmail,
              password,
            });
      setAuthenticatedUser(user);
      router.replace("/");
    } catch (err) {
      if (err instanceof AuthApiError) {
        setFormError(err.message);
      } else if (err instanceof Error) {
        setFormError(err.message);
      } else {
        setFormError("Unable to complete authentication request.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="min-h-screen flex flex-col justify-between bg-[var(--campus-canvas)] text-[var(--campus-text)] p-4 sm:p-8">
      <header className="max-w-5xl w-full mx-auto flex items-center justify-between gap-4">
        <div className="flex items-center gap-2.5">
          <div
            className="w-8 h-8 rounded-xl flex items-center justify-center text-white text-sm font-bold shadow-sm"
            style={{ background: "linear-gradient(135deg, #2864E8 0%, #8264E8 100%)" }}
          >
            C
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight">CampusOS</div>
            <div className="text-[11px] text-[var(--campus-muted)]">
              University Operating Environment · Identity Foundation
            </div>
          </div>
        </div>

        <button
          type="button"
          onClick={toggleLightDark}
          aria-label="Toggle Light or Dark Theme"
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-medium cursor-pointer hover:border-[#2864E8]"
        >
          {resolvedTheme === "dark" ? (
            <Sun className="w-3.5 h-3.5 text-amber-400" aria-hidden="true" />
          ) : (
            <Moon className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
          )}
          <span>{resolvedTheme === "dark" ? "Light" : "Dark"}</span>
        </button>
      </header>

      <div className="max-w-5xl w-full mx-auto my-8 grid grid-cols-1 lg:grid-cols-12 gap-6 items-center">
        {/* Left product & boundary column */}
        <section
          aria-label="CampusOS Authentication Overview"
          className="lg:col-span-6 rounded-2xl p-6 sm:p-8 text-white shadow-xl space-y-5"
          style={{
            background: "linear-gradient(145deg, #10182B 0%, #172546 65%, #232A5C 100%)",
          }}
        >
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-white/10 text-[11px] font-semibold">
            <ShieldCheck className="w-3.5 h-3.5 text-[#8264E8]" aria-hidden="true" />
            <span>Global Identity & Server-Side Session Security</span>
          </div>

          <div className="space-y-2">
            <h1 className="text-2xl sm:text-3xl font-bold tracking-tight">
              {mode === "login" ? "Sign in to CampusOS" : "Create your CampusOS Identity"}
            </h1>
            <p className="text-sm text-slate-300 leading-relaxed">
              One university. One connected platform. Complete institutional management.
            </p>
          </div>

          <div className="space-y-2.5 text-xs text-slate-200 bg-white/5 border border-white/10 rounded-xl p-4">
            <div className="font-semibold text-white">Security & Tenant Boundary Notice</div>
            <ul className="space-y-1.5 list-disc pl-4 text-slate-300">
              <li>
                Passwords are verified with Argon2id; sessions use server-side hashed tokens stored
                in <code className="text-slate-100">HttpOnly</code> cookies (never{" "}
                <code className="text-slate-100">localStorage</code>).
              </li>
              <li>
                Global sign-in establishes your identity only. It does not automatically grant
                access to any university tenant or departmental module.
              </li>
              <li>
                Institutional OIDC/SSO (Google & Microsoft) is structurally prepared and disabled
                until university identity provider credentials are configured.
              </li>
            </ul>
          </div>
        </section>

        {/* Right authentication card */}
        <section
          aria-label={mode === "login" ? "Sign in form" : "Registration form"}
          className="lg:col-span-6 rounded-2xl border border-[var(--campus-border)] bg-[var(--campus-surface)] p-6 sm:p-8 shadow-xl space-y-5"
        >
          <div className="flex items-center justify-between border-b border-[var(--campus-border)] pb-3">
            <div className="flex items-center gap-2">
              {mode === "login" ? (
                <KeyRound className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
              ) : (
                <UserPlus className="w-4 h-4 text-[#8264E8]" aria-hidden="true" />
              )}
              <h2 className="text-base font-bold">
                {mode === "login" ? "Account Sign-In" : "Register Account"}
              </h2>
            </div>
            {mode === "login" ? (
              policy === null || policy.allow_self_registration ? (
                <Link
                  href="/register"
                  className="text-xs font-semibold text-[#2864E8] hover:underline"
                >
                  Create account →
                </Link>
              ) : null
            ) : (
              <Link href="/login" className="text-xs font-semibold text-[#2864E8] hover:underline">
                Back to sign in →
              </Link>
            )}
          </div>

          {authError && (
            <div
              role="alert"
              className="p-3 rounded-xl border border-amber-500/35 bg-amber-500/10 text-xs flex items-start gap-2"
            >
              <AlertCircle className="w-4 h-4 text-amber-500 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{authError}</span>
            </div>
          )}

          {formError && (
            <div
              role="alert"
              className="p-3 rounded-xl border border-rose-500/35 bg-rose-500/10 text-xs text-rose-700 dark:text-rose-300 flex items-start gap-2"
            >
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{formError}</span>
            </div>
          )}

          {selfRegDisabled ? (
            <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs space-y-2">
              <p className="font-semibold">Self-registration is currently disabled</p>
              <p className="text-[var(--campus-muted)]">
                Your administrator or deployment policy restricts direct account registration. Please
                sign in with an existing account or contact your institution administrator.
              </p>
              <Link
                href="/login"
                className="inline-block px-3 py-1.5 rounded-lg bg-[#2864E8] text-white font-semibold"
              >
                Return to Sign-In
              </Link>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="space-y-4" noValidate>
              {mode === "register" && (
                <div className="space-y-1">
                  <label htmlFor="auth-full-name" className="block text-xs font-semibold">
                    Full Name
                  </label>
                  <input
                    id="auth-full-name"
                    name="full_name"
                    type="text"
                    autoComplete="name"
                    required
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    placeholder="e.g. Aarav Sharma"
                    className="w-full px-3 py-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-sm outline-none focus:border-[#2864E8]"
                  />
                </div>
              )}

              <div className="space-y-1">
                <label htmlFor="auth-email" className="block text-xs font-semibold">
                  Institutional or Personal Email
                </label>
                <input
                  id="auth-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="name@university.edu"
                  className="w-full px-3 py-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-sm outline-none focus:border-[#2864E8]"
                />
              </div>

              <div className="space-y-1">
                <label htmlFor="auth-password" className="block text-xs font-semibold">
                  Password
                </label>
                <input
                  id="auth-password"
                  name="password"
                  type="password"
                  autoComplete={mode === "login" ? "current-password" : "new-password"}
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={
                    mode === "register" ? "Minimum 12 characters" : "Enter your password"
                  }
                  className="w-full px-3 py-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-sm outline-none focus:border-[#2864E8]"
                />
              </div>

              {mode === "register" && (
                <div className="space-y-1">
                  <label htmlFor="auth-confirm-password" className="block text-xs font-semibold">
                    Confirm Password
                  </label>
                  <input
                    id="auth-confirm-password"
                    name="confirm_password"
                    type="password"
                    autoComplete="new-password"
                    required
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Re-enter password"
                    className="w-full px-3 py-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-sm outline-none focus:border-[#2864E8]"
                  />
                </div>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="w-full py-2.5 px-4 rounded-xl text-sm font-semibold text-white shadow-sm cursor-pointer disabled:opacity-60"
                style={{ background: "linear-gradient(135deg, #2864E8 0%, #8264E8 100%)" }}
              >
                {submitting
                  ? mode === "login"
                    ? "Signing in..."
                    : "Creating account..."
                  : mode === "login"
                    ? "Sign In"
                    : "Create Account"}
              </button>
            </form>
          )}

          {/* Planned OIDC / SSO Providers (Explicitly Not Configured) */}
          <div className="pt-3 border-t border-[var(--campus-border)] space-y-2">
            <div className="flex items-center justify-between text-[11px] text-[var(--campus-muted)]">
              <span className="font-semibold">Institutional SSO (OIDC)</span>
              <span className="inline-flex items-center gap-1">
                <Lock className="w-3 h-3" aria-hidden="true" />
                Not Configured
              </span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {(policy?.oidc_providers ?? [
                { id: "google", name: "Google Workspace SSO", status: "not_configured" },
                { id: "microsoft", name: "Microsoft Entra ID SSO", status: "not_configured" },
              ]).map((provider) => (
                <button
                  key={provider.id}
                  type="button"
                  disabled
                  title="OIDC provider credentials are not configured in this milestone"
                  className="px-3 py-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs text-[var(--campus-muted)] opacity-70 cursor-not-allowed text-left"
                >
                  {provider.name}
                </button>
              ))}
            </div>
          </div>
        </section>
      </div>

      <footer className="max-w-5xl w-full mx-auto text-center text-[11px] text-[var(--campus-muted)]">
        CampusOS Authentication Foundation · Backend verification enforced on every API request
      </footer>
    </main>
  );
}
