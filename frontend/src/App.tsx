import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { isAuthenticated } from "./api/client";
import Sidebar from "./components/Sidebar";
import AgenticChat from "./pages/AgenticChat";
import Applications from "./pages/Applications";
import Intake from "./pages/Intake";
import Login from "./pages/Login";
import Overview from "./pages/Overview";
import Profile from "./pages/Profile";
import StartInventoryIntake from "./pages/StartInventoryIntake";
import StartSchematicBuilder from "./pages/StartSchematicBuilder";
import Tracker from "./pages/Tracker";

function RequireAuth({ children }: { children: React.ReactNode }) {
  const location = useLocation();
  if (!isAuthenticated()) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }
  return <>{children}</>;
}

function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <div style={{ display: "flex", minHeight: "100vh" }}>
      <Sidebar />
      <main style={{ flex: 1, overflowY: "auto" }}>{children}</main>
    </div>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        path="/*"
        element={
          <RequireAuth>
            <AppLayout>
              <Routes>
                <Route path="/" element={<Overview />} />
                <Route path="/intake" element={<Intake />} />
                <Route path="/applications" element={<Applications />} />
                <Route path="/tracker" element={<Tracker />} />
                <Route path="/profile" element={<Profile />} />
                <Route path="/onboarding/start" element={<StartInventoryIntake />} />
                <Route path="/onboarding/schematic/start" element={<StartSchematicBuilder />} />
                <Route path="/onboarding/chat/:sessionId" element={<AgenticChat />} />
              </Routes>
            </AppLayout>
          </RequireAuth>
        }
      />
    </Routes>
  );
}
