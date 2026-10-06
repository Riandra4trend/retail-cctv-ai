/** Route table for the authenticated app. Pages are code-split per route. */
import { lazy, type ReactNode } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import { useMe } from '@/auth/MeProvider';
import { firstAccessiblePath, type AccessKey } from './nav';
import { NotFoundPage } from './pages/SystemPages';
import { RequireAccess } from './RequireAccess';
import { AppShell } from './shell/AppShell';
import { useStoreContext } from './StoreProvider';

const DashboardPage = lazy(() => import('@/features/dashboard/DashboardPage'));
const LiveViewPage = lazy(() => import('@/features/live/LiveViewPage'));
const EventsPage = lazy(() => import('@/features/events/EventsPage'));
const EventDetailPage = lazy(() => import('@/features/events/EventDetailPage'));
const CamerasPage = lazy(() => import('@/features/cameras/CamerasPage'));
const CameraDetailPage = lazy(() => import('@/features/cameras/CameraDetailPage'));
const ZonesPage = lazy(() => import('@/features/zones/ZonesPage'));
const ShiftsPage = lazy(() => import('@/features/shifts/ShiftsPage'));
const RulesPage = lazy(() => import('@/features/rules/RulesPage'));
const RuleEditorPage = lazy(() => import('@/features/rules/RuleEditorPage'));
const WorkforceReportPage = lazy(() => import('@/features/reports/WorkforceReportPage'));
const CustomerReportPage = lazy(() => import('@/features/reports/CustomerReportPage'));
const ComparisonPage = lazy(() => import('@/features/reports/ComparisonPage'));
const SummariesPage = lazy(() => import('@/features/reports/SummariesPage'));
const PilotKpisPage = lazy(() => import('@/features/reports/PilotKpisPage'));
const AskStorePage = lazy(() => import('@/features/chat/AskStorePage'));
const UsersPage = lazy(() => import('@/features/admin/UsersPage'));
const AuditLogPage = lazy(() => import('@/features/admin/AuditLogPage'));
const RetentionPage = lazy(() => import('@/features/admin/RetentionPage'));
const OrganizationPage = lazy(() => import('@/features/admin/OrganizationPage'));
const ChannelsPage = lazy(() => import('@/features/admin/ChannelsPage'));
const StoresPage = lazy(() => import('@/features/admin/StoresPage'));
const HealthPage = lazy(() => import('@/features/admin/HealthPage'));
const DatasetPage = lazy(() => import('@/features/admin/DatasetPage'));

function guard(rule: AccessKey, page: ReactNode) {
  return <RequireAccess rule={rule}>{page}</RequireAccess>;
}

function HomeRedirect() {
  const { can } = useMe();
  const { storeId } = useStoreContext();
  return <Navigate to={firstAccessiblePath({ can, storeId }) ?? '/dashboard'} replace />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<HomeRedirect />} />
        <Route path="auth/*" element={<HomeRedirect />} />
        <Route path="dashboard" element={guard('dashboard', <DashboardPage />)} />
        <Route path="live" element={guard('live', <LiveViewPage />)} />
        <Route path="events" element={guard('events', <EventsPage />)} />
        <Route path="events/:eventId" element={guard('events', <EventDetailPage />)} />
        <Route path="cameras" element={guard('cameras', <CamerasPage />)} />
        <Route path="cameras/:cameraId" element={guard('cameras', <CameraDetailPage />)} />
        <Route path="zones" element={guard('zones', <ZonesPage />)} />
        <Route path="shifts" element={guard('shifts', <ShiftsPage />)} />
        <Route path="rules" element={guard('rules', <RulesPage />)} />
        <Route path="rules/new" element={guard('rules', <RuleEditorPage />)} />
        <Route path="rules/:ruleId" element={guard('rules', <RuleEditorPage />)} />
        <Route path="reports/workforce" element={guard('workforce', <WorkforceReportPage />)} />
        <Route path="reports/customer" element={guard('customer', <CustomerReportPage />)} />
        <Route path="reports/comparison" element={guard('comparison', <ComparisonPage />)} />
        <Route path="reports/summaries" element={guard('summaries', <SummariesPage />)} />
        <Route path="reports/kpis" element={guard('kpis', <PilotKpisPage />)} />
        <Route path="ask" element={guard('ask', <AskStorePage />)} />
        <Route path="admin/users" element={guard('users', <UsersPage />)} />
        <Route path="admin/audit" element={guard('audit', <AuditLogPage />)} />
        <Route path="admin/retention" element={guard('retention', <RetentionPage />)} />
        <Route path="admin/organization" element={guard('organization', <OrganizationPage />)} />
        <Route path="admin/channels" element={guard('channels', <ChannelsPage />)} />
        <Route path="admin/stores" element={guard('stores', <StoresPage />)} />
        <Route path="admin/health" element={guard('health', <HealthPage />)} />
        <Route path="admin/dataset" element={guard('dataset', <DatasetPage />)} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
