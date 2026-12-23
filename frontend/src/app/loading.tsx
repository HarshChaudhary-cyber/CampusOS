import { LoadingState } from "@/components/ui/StatusStates";

export default function GlobalLoading() {
  return (
    <main className="min-h-screen flex items-center justify-center bg-[var(--campus-canvas)]">
      <LoadingState label="Initializing CampusOS Desktop Environment..." />
    </main>
  );
}
