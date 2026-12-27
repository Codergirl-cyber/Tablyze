import DashboardWorkspace from "../components/DashboardWorkspace";
import { requireServerSession } from "../lib/auth";

export default async function DashboardPage() {
  const { user } = await requireServerSession("/dashboard");
  return <DashboardWorkspace userEmail={user.email ?? null} />;
}
