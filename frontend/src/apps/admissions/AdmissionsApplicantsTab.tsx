"use client";

import React, { useState } from "react";
import { CheckCircle2, Edit3, Plus, Search, ShieldAlert } from "lucide-react";
import { ApplicantDetailItem, ApplicantStatus, ApplicantSummaryItem } from "@/types/api";
import {
  createApplicant,
  fetchApplicantDetail,
  formatAdmissionsApiError,
  updateApplicant,
} from "@/lib/admissions-client";
import {
  AdmissionsStatusBadge,
  formatShortDateTime,
} from "@/apps/admissions/admissions-helpers";
import { EmptyState } from "@/components/ui/StatusStates";

export function AdmissionsApplicantsTab({
  applicants,
  total,
  page,
  pageSize,
  searchQuery,
  statusFilter,
  canManageApplicants,
  busy,
  onSearchChange,
  onStatusFilterChange,
  onPageChange,
  onBusyChange,
  onError,
  onSuccess,
  onSessionExpired,
  onReload,
}: {
  applicants: ApplicantSummaryItem[];
  total: number;
  page: number;
  pageSize: number;
  searchQuery: string;
  statusFilter: string;
  canManageApplicants: boolean;
  busy: boolean;
  onSearchChange: (q: string) => void;
  onStatusFilterChange: (s: string) => void;
  onPageChange: (nextPage: number) => void;
  onBusyChange: (b: boolean) => void;
  onError: (msg: string) => void;
  onSuccess: (msg: string) => void;
  onSessionExpired: () => void;
  onReload: () => Promise<void>;
}) {
  const [selectedApplicant, setSelectedApplicant] = useState<ApplicantDetailItem | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [formOpen, setFormOpen] = useState(false);
  const [editingApplicant, setEditingApplicant] = useState<ApplicantDetailItem | null>(null);
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [dob, setDob] = useState("");
  const [address, setAddress] = useState("");
  const [city, setCity] = useState("");
  const [stateName, setStateName] = useState("");
  const [countryCode, setCountryCode] = useState("");
  const [guardianName, setGuardianName] = useState("");
  const [guardianPhone, setGuardianPhone] = useState("");
  const [applicantStatus, setApplicantStatus] = useState<ApplicantStatus>("active");

  const openCreate = () => {
    setEditingApplicant(null);
    setFullName("");
    setEmail("");
    setPhone("");
    setDob("");
    setAddress("");
    setCity("");
    setStateName("");
    setCountryCode("");
    setGuardianName("");
    setGuardianPhone("");
    setApplicantStatus("active");
    setFormOpen(true);
  };

  const openEdit = (detail: ApplicantDetailItem) => {
    setEditingApplicant(detail);
    setFullName(detail.full_name);
    setEmail(detail.normalized_email);
    setPhone(detail.phone_number ?? "");
    setDob(detail.date_of_birth ?? "");
    setAddress(detail.contact_address ?? "");
    setCity(detail.city ?? "");
    setStateName(detail.state ?? "");
    setCountryCode(detail.country_code ?? "");
    setGuardianName(detail.guardian_name ?? "");
    setGuardianPhone(detail.guardian_phone ?? "");
    setApplicantStatus(detail.status);
    setFormOpen(true);
  };

  const loadDetail = async (applicantId: string) => {
    setDetailLoading(true);
    try {
      const detail = await fetchApplicantDetail(applicantId);
      setSelectedApplicant(detail);
    } catch (err) {
      const parsed = formatAdmissionsApiError(err, "Failed to load applicant profile.");
      if (parsed.isSessionExpired) onSessionExpired();
      onError(parsed.message);
    } finally {
      setDetailLoading(false);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (fullName.trim().length < 2) {
      onError("Applicant full name must be at least 2 characters.");
      return;
    }
    if (!email.trim().includes("@")) {
      onError("Enter a valid email address.");
      return;
    }
    if (countryCode.trim() && !/^[A-Za-z]{2}$/.test(countryCode.trim())) {
      onError("Country code must be a 2-letter ISO alpha-2 code (e.g. IN).");
      return;
    }

    onBusyChange(true);
    try {
      let saved: ApplicantDetailItem;
      if (editingApplicant) {
        saved = await updateApplicant(editingApplicant.id, {
          full_name: fullName.trim(),
          email: email.trim().toLowerCase(),
          phone_number: phone.trim() || null,
          date_of_birth: dob.trim() || null,
          contact_address: address.trim() || null,
          city: city.trim() || null,
          state: stateName.trim() || null,
          country_code: countryCode.trim() ? countryCode.trim().toUpperCase() : null,
          guardian_name: guardianName.trim() || null,
          guardian_phone: guardianPhone.trim() || null,
          status: applicantStatus,
        });
        onSuccess(`Applicant ${saved.full_name} updated.`);
      } else {
        saved = await createApplicant({
          full_name: fullName.trim(),
          email: email.trim().toLowerCase(),
          phone_number: phone.trim() || null,
          date_of_birth: dob.trim() || null,
          contact_address: address.trim() || null,
          city: city.trim() || null,
          state: stateName.trim() || null,
          country_code: countryCode.trim() ? countryCode.trim().toUpperCase() : null,
          guardian_name: guardianName.trim() || null,
          guardian_phone: guardianPhone.trim() || null,
        });
        onSuccess(`Applicant ${saved.full_name} registered (${saved.normalized_email}).`);
      }
      setFormOpen(false);
      setEditingApplicant(null);
      setSelectedApplicant(saved);
      await onReload();
    } catch (err) {
      const parsed = formatAdmissionsApiError(err, "Failed to save applicant record.");
      if (parsed.isSessionExpired) onSessionExpired();
      onError(parsed.message);
    } finally {
      onBusyChange(false);
    }
  };

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="space-y-4">
      <div className="p-2.5 rounded-lg border border-slate-500/25 bg-[var(--campus-canvas)] flex items-center gap-2 text-[11px] text-[var(--campus-muted)]">
        <ShieldAlert className="w-3.5 h-3.5 text-[#8264E8] shrink-0" aria-hidden="true" />
        <span>
          Directory rows show summary metadata only (phone, DOB, address, and guardian details are
          protected inside individual detail views). Email deduplicates per university and never
          grants login or verified identity.
        </span>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search
              className="w-3.5 h-3.5 text-[var(--campus-muted)] absolute left-2.5 top-2.5"
              aria-hidden="true"
            />
            <input
              type="search"
              aria-label="Search applicants"
              value={searchQuery}
              onChange={(e) => {
                onPageChange(0);
                onSearchChange(e.target.value);
              }}
              placeholder="Search name or email..."
              className="pl-8 pr-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            />
          </div>
          <select
            aria-label="Filter applicants by status"
            value={statusFilter}
            onChange={(e) => {
              onPageChange(0);
              onStatusFilterChange(e.target.value);
            }}
            className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
          >
            <option value="">All statuses</option>
            <option value="active">Active</option>
            <option value="inactive">Inactive</option>
            <option value="archived">Archived</option>
          </select>
        </div>

        {canManageApplicants && (
          <button
            type="button"
            onClick={openCreate}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] hover:bg-[#1f54c9] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Register Applicant</span>
          </button>
        )}
      </div>

      {formOpen && canManageApplicants && (
        <form
          onSubmit={(e) => void handleSave(e)}
          className="p-4 rounded-xl border border-[#2864E8]/40 bg-[var(--campus-canvas)] space-y-3"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-bold">
              {editingApplicant
                ? `Edit Applicant (${editingApplicant.full_name})`
                : "Register New Applicant"}
            </h3>
            <button
              type="button"
              onClick={() => {
                setFormOpen(false);
                setEditingApplicant(null);
              }}
              className="text-xs text-[var(--campus-muted)] hover:underline cursor-pointer"
            >
              Cancel
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <div>
              <label htmlFor="applicant-name" className="block text-[11px] font-semibold mb-1">
                Full Legal Name
              </label>
              <input
                id="applicant-name"
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="e.g. Riya Sharma"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="applicant-email" className="block text-[11px] font-semibold mb-1">
                Email Address
              </label>
              <input
                id="applicant-email"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="applicant@example.org"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="applicant-phone" className="block text-[11px] font-semibold mb-1">
                Phone Number (Optional)
              </label>
              <input
                id="applicant-phone"
                type="text"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                placeholder="+91 9876543210"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-4 gap-2.5">
            <div>
              <label htmlFor="applicant-dob" className="block text-[11px] font-semibold mb-1">
                Date of Birth (Optional)
              </label>
              <input
                id="applicant-dob"
                type="date"
                value={dob}
                onChange={(e) => setDob(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="applicant-city" className="block text-[11px] font-semibold mb-1">
                City
              </label>
              <input
                id="applicant-city"
                type="text"
                value={city}
                onChange={(e) => setCity(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="applicant-state" className="block text-[11px] font-semibold mb-1">
                State / Province
              </label>
              <input
                id="applicant-state"
                type="text"
                value={stateName}
                onChange={(e) => setStateName(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="applicant-country" className="block text-[11px] font-semibold mb-1">
                Country (ISO-2)
              </label>
              <input
                id="applicant-country"
                type="text"
                maxLength={2}
                value={countryCode}
                onChange={(e) => setCountryCode(e.target.value.toUpperCase())}
                placeholder="IN"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs uppercase"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <div>
              <label htmlFor="applicant-address" className="block text-[11px] font-semibold mb-1">
                Contact Address
              </label>
              <input
                id="applicant-address"
                type="text"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="applicant-guardian" className="block text-[11px] font-semibold mb-1">
                Guardian Name
              </label>
              <input
                id="applicant-guardian"
                type="text"
                value={guardianName}
                onChange={(e) => setGuardianName(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label
                htmlFor="applicant-guardian-phone"
                className="block text-[11px] font-semibold mb-1"
              >
                Guardian Phone
              </label>
              <input
                id="applicant-guardian-phone"
                type="text"
                value={guardianPhone}
                onChange={(e) => setGuardianPhone(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
          </div>

          {editingApplicant && (
            <div className="max-w-xs">
              <label htmlFor="applicant-status" className="block text-[11px] font-semibold mb-1">
                Applicant Status
              </label>
              <select
                id="applicant-status"
                value={applicantStatus}
                onChange={(e) => setApplicantStatus(e.target.value as ApplicantStatus)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="active">Active</option>
                <option value="inactive">Inactive</option>
                <option value="archived">Archived (Read-only)</option>
              </select>
            </div>
          )}

          <div className="flex justify-end gap-2">
            <button
              type="submit"
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
            >
              <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{editingApplicant ? "Save Applicant" : "Register Applicant"}</span>
            </button>
          </div>
        </form>
      )}

      {applicants.length === 0 ? (
        <EmptyState
          title="No applicants found"
          description="Register a prospective student or adjust your search criteria."
        />
      ) : (
        <div className="space-y-2">
          <div className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
            <table className="w-full text-left text-xs">
              <thead className="bg-[var(--campus-canvas)] text-[11px] uppercase text-[var(--campus-muted)]">
                <tr>
                  <th className="px-3 py-2">Full Name</th>
                  <th className="px-3 py-2">Normalized Email</th>
                  <th className="px-3 py-2">Status</th>
                  <th className="px-3 py-2">Updated</th>
                  <th className="px-3 py-2 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--campus-border)]">
                {applicants.map((a) => (
                  <tr key={a.id} className="bg-[var(--campus-surface)]">
                    <td className="px-3 py-2 font-semibold">{a.full_name}</td>
                    <td className="px-3 py-2 font-mono text-[11px]">{a.normalized_email}</td>
                    <td className="px-3 py-2">
                      <AdmissionsStatusBadge status={a.status} />
                    </td>
                    <td className="px-3 py-2 text-[11px] text-[var(--campus-muted)]">
                      {formatShortDateTime(a.updated_at)}
                    </td>
                    <td className="px-3 py-2 text-right space-x-1.5">
                      <button
                        type="button"
                        onClick={() => void loadDetail(a.id)}
                        className="px-2 py-1 rounded border border-[var(--campus-border)] hover:border-[#2864E8] text-[11px] font-semibold cursor-pointer"
                      >
                        View Profile
                      </button>
                      {canManageApplicants && a.status !== "archived" && (
                        <button
                          type="button"
                          onClick={async () => {
                            setDetailLoading(true);
                            try {
                              const detail = await fetchApplicantDetail(a.id);
                              openEdit(detail);
                            } catch (err) {
                              const parsed = formatAdmissionsApiError(err, "Failed to load.");
                              if (parsed.isSessionExpired) onSessionExpired();
                              onError(parsed.message);
                            } finally {
                              setDetailLoading(false);
                            }
                          }}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded border border-[var(--campus-border)] hover:border-[#2864E8] text-[11px] font-semibold cursor-pointer"
                        >
                          <Edit3 className="w-3 h-3" aria-hidden="true" />
                          <span>Edit</span>
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {totalPages > 1 && (
            <div className="flex items-center justify-between pt-1 text-xs">
              <span className="text-[var(--campus-muted)]">
                Showing {page * pageSize + 1}–{Math.min((page + 1) * pageSize, total)} of {total}
              </span>
              <div className="flex gap-1.5">
                <button
                  type="button"
                  disabled={page === 0}
                  onClick={() => onPageChange(page - 1)}
                  className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] disabled:opacity-40 cursor-pointer"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={page + 1 >= totalPages}
                  onClick={() => onPageChange(page + 1)}
                  className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] disabled:opacity-40 cursor-pointer"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {detailLoading && (
        <p className="text-xs text-[var(--campus-muted)]">Loading applicant profile...</p>
      )}

      {selectedApplicant && (
        <section
          aria-label={`Applicant Profile ${selectedApplicant.full_name}`}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-bold">{selectedApplicant.full_name}</h3>
              <AdmissionsStatusBadge status={selectedApplicant.status} />
            </div>
            <button
              type="button"
              onClick={() => setSelectedApplicant(null)}
              className="text-xs text-[var(--campus-muted)] hover:underline cursor-pointer"
            >
              Close Profile
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 text-xs">
            <div>
              <span className="block text-[10px] uppercase text-[var(--campus-muted)]">
                Email (Deduplication Key)
              </span>
              <span className="font-mono">{selectedApplicant.normalized_email}</span>
            </div>
            <div>
              <span className="block text-[10px] uppercase text-[var(--campus-muted)]">Phone</span>
              <span>{selectedApplicant.phone_number ?? "Not provided"}</span>
            </div>
            <div>
              <span className="block text-[10px] uppercase text-[var(--campus-muted)]">
                Date of Birth
              </span>
              <span>{selectedApplicant.date_of_birth ?? "Not provided"}</span>
            </div>
            <div className="sm:col-span-2">
              <span className="block text-[10px] uppercase text-[var(--campus-muted)]">
                Address
              </span>
              <span>
                {[
                  selectedApplicant.contact_address,
                  selectedApplicant.city,
                  selectedApplicant.state,
                  selectedApplicant.country_code,
                ]
                  .filter(Boolean)
                  .join(", ") || "Not provided"}
              </span>
            </div>
            <div>
              <span className="block text-[10px] uppercase text-[var(--campus-muted)]">
                Guardian
              </span>
              <span>
                {[selectedApplicant.guardian_name, selectedApplicant.guardian_phone]
                  .filter(Boolean)
                  .join(" · ") || "Not provided"}
              </span>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
