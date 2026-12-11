import { Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import { useAuth } from "./auth/AuthContext";
import { FiltersProvider } from "./filters/FiltersContext";
import { useSetupStatus } from "./hooks/useSetupStatus";
import AboutPage from "./pages/AboutPage";
import AdminOverviewPage from "./pages/AdminOverviewPage";
import BackfillPage from "./pages/BackfillPage";
import BriefingPage from "./pages/BriefingPage";
import ExecAdoptionPage from "./pages/ExecAdoptionPage";
import ExecCostPage from "./pages/ExecCostPage";
import LoginPage from "./pages/LoginPage";
import OverviewPage from "./pages/OverviewPage";
import PersonalPage from "./pages/PersonalPage";
import RunHistoryPage from "./pages/RunHistoryPage";
import SettingsPage from "./pages/SettingsPage";
import SetupGuidePage from "./pages/SetupGuidePage";
import ConversationsPage from "./pages/ConversationsPage";
import ToolsPage from "./pages/ToolsPage";
import CostPage from "./pages/CostPage";
import PromptQualityPage from "./pages/PromptQualityPage";
import FrustratedPromptsPage from "./pages/FrustratedPromptsPage";
import PeopleCoachingPage from "./pages/PeopleCoachingPage";
import LaggardsPage from "./pages/LaggardsPage";
import CoachingPairsPage from "./pages/CoachingPairsPage";
import LeaderboardsPage from "./pages/LeaderboardsPage";
import LicencesPage from "./pages/LicencesPage";
import OpportunitiesPage from "./pages/OpportunitiesPage";
import PatternsPage from "./pages/PatternsPage";
import WhereUsedPage from "./pages/WhereUsedPage";
import UseCasesPage from "./pages/UseCasesPage";
import SchedulesPage from "./pages/SchedulesPage";
import WastagePage from "./pages/WastagePage";
import UsagePage from "./pages/UsagePage";
import SourceComparisonPage from "./pages/SourceComparisonPage";
import UsersPage from "./pages/UsersPage";

export default function App() {
  const { user, loading } = useAuth();
  const { configured, checked } = useSetupStatus(user?.role === "admin");

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center text-slate-500">
        Loading…
      </div>
    );
  }

  if (!user) {
    return <LoginPage />;
  }

  // First run: send admins straight to Settings (where the wizard opens itself)
  // until a connection is configured. Non-admins carry on to the dashboards and
  // see the usual empty states.
  const needsSetup = checked && !configured && user.role === "admin";

  // Org pages are gated on the server too; this only keeps the SPA from showing
  // a page that would answer 403. Someone without access is sent to their own
  // view rather than a dead end.
  const org = (element: JSX.Element) =>
    user.can_view_org ? element : <Navigate to="/" replace />;
  const exec = (element: JSX.Element) =>
    user.can_view_exec ? element : <Navigate to="/" replace />;
  const admin = (element: JSX.Element) =>
    user.role === "admin" ? element : <Navigate to="/" replace />;

  // People land on their own data. Administrators without a reporting group
  // have none, so they land on the admin overview; anyone else with no
  // personal view lands where `docs/consolidation.md` → Navigation puts them:
  // the organisation on the Overview, an executive on the briefing. Organisation
  // access implies executive access, so the organisation test comes first.
  const landing = needsSetup ? (
    <Navigate to="/settings" replace />
  ) : user.has_personal_view ? (
    <PersonalPage />
  ) : user.can_view_org ? (
    <OverviewPage />
  ) : user.can_view_exec ? (
    <BriefingPage />
  ) : user.role === "admin" ? (
    <Navigate to="/admin-overview" replace />
  ) : (
    <PersonalPage />
  );
  const personal = (element: JSX.Element) =>
    user.has_personal_view ? element : <Navigate to="/" replace />;

  return (
    <FiltersProvider enabled={user.can_view_org}>
      <Layout>
        <Routes>
          <Route path="/" element={landing} />
          <Route path="/me" element={personal(<PersonalPage />)} />
          <Route path="/overview" element={exec(<OverviewPage />)} />
          <Route path="/briefing" element={exec(<BriefingPage />)} />
          <Route path="/adoption" element={exec(<ExecAdoptionPage />)} />
        <Route path="/cost-summary" element={exec(<ExecCostPage />)} />
          <Route path="/usage" element={org(<UsagePage />)} />
          <Route path="/where-used" element={org(<WhereUsedPage />)} />
          <Route path="/source-comparison" element={org(<SourceComparisonPage />)} />
          <Route path="/leaderboards" element={org(<LeaderboardsPage />)} />
          <Route path="/apps" element={org(<Navigate to="/usage" replace />)} />
          <Route path="/laggards" element={org(<LaggardsPage />)} />
          <Route path="/coaching-pairs" element={org(<CoachingPairsPage />)} />
          <Route path="/conversations" element={org(<ConversationsPage />)} />
          {/* The page was /tasks until phase 7b widened it past Cowork. Kept so
              a bookmark or a link in an older briefing still lands on it. */}
          <Route path="/tasks" element={<Navigate to="/conversations" replace />} />
          <Route path="/prompt-quality" element={org(<PromptQualityPage />)} />
          <Route path="/frustrated-prompts" element={org(<FrustratedPromptsPage />)} />
          <Route path="/people-coaching" element={org(<PeopleCoachingPage />)} />
          {/* The page was /delegation until phase 7c folded Delegation into
              Prompt quality. Kept for the same reason as /tasks above: a
              bookmark, or a link in a briefing somebody was sent weeks ago,
              still has to land on the page that answers it. */}
          <Route path="/delegation" element={<Navigate to="/prompt-quality" replace />} />
          <Route path="/use-cases" element={org(<UseCasesPage />)} />
          <Route path="/opportunities" element={org(<OpportunitiesPage />)} />
          <Route path="/patterns" element={org(<PatternsPage />)} />
          <Route path="/cost" element={org(<CostPage />)} />
          <Route path="/licences" element={org(<LicencesPage />)} />
          <Route path="/tools" element={org(<ToolsPage />)} />
          <Route path="/schedules" element={org(<SchedulesPage />)} />
          <Route path="/wastage" element={org(<WastagePage />)} />
          <Route path="/users" element={org(<UsersPage />)} />
          <Route path="/help" element={admin(<SetupGuidePage />)} />
          <Route path="/about" element={<AboutPage />} />
          <Route path="/admin-overview" element={admin(<AdminOverviewPage />)} />
        <Route path="/settings" element={admin(<SettingsPage />)} />
          <Route path="/backfill" element={admin(<BackfillPage />)} />
          <Route path="/run-history" element={admin(<RunHistoryPage />)} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Layout>
    </FiltersProvider>
  );
}
