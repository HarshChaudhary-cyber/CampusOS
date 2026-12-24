import { ProtectedRoute } from "@/components/auth/ProtectedRoute";
import { DesktopShell } from "@/shell/DesktopShell";

export default function CampusOSEntryPage() {
  return (
    <ProtectedRoute>
      <DesktopShell />
    </ProtectedRoute>
  );
}
