import DashboardWorkspace from "./components/DashboardWorkspace";
import { getServerSession } from "./lib/auth";

export default async function Home() {
  const auth = await getServerSession();
  return <DashboardWorkspace userEmail={auth?.user.email ?? null} />;
}
