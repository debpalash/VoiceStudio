import { cards, type ToolId } from '@/features/tools/tool-catalogue';
import { createRootRoute, createRoute, lazyRouteComponent, redirect } from '@tanstack/react-router';
import { AppShell } from '@/components/app-shell/app-shell';
import { readLastSettingsRoute } from '@/lib/settings-route';
import { NotFoundPage } from '@/components/not-found-page';

const HomePage = lazyRouteComponent(() => import('@/features/home/home-page'), 'HomePage');

const ClonePage = lazyRouteComponent(() => import('@/features/clone/clone-page'), 'ClonePage');
const SpeechPage = lazyRouteComponent(() => import('@/features/speech/speech-page'), 'SpeechPage');
const DesignPage = lazyRouteComponent(() => import('@/features/design/design-page'), 'DesignPage');
const DubPage = lazyRouteComponent(() => import('@/features/dub/dub-page'), 'DubPage');
const BatchPage = lazyRouteComponent(() => import('@/features/batch/batch-page'), 'BatchPage');
const GalleryPage = lazyRouteComponent(
  () => import('@/features/gallery/gallery-page'),
  'GalleryPage',
);
const TranscriptionsPage = lazyRouteComponent(
  () => import('@/features/transcriptions/transcriptions-page'),
  'TranscriptionsPage',
);
const StoriesPage = lazyRouteComponent(
  () => import('@/features/longform/longform-page'),
  'StoriesPage',
);
const AudiobookPage = lazyRouteComponent(
  () => import('@/features/longform/longform-page'),
  'AudiobookPage',
);
const ProjectsPage = lazyRouteComponent(
  () => import('@/features/projects/projects-page'),
  'ProjectsPage',
);
const WorkflowsPage = lazyRouteComponent(
  () => import('@/features/workflows/workflows-page'),
  'WorkflowsPage',
);
// Calls lives beside the workflow canvas (a call step hands off to it), so it
// shares the page but opens on the Calls view instead of the canvas.
const CallsPage = lazyRouteComponent(
  () => import('@/features/workflows/workflows-page'),
  'WorkflowCallsPage',
);
const MakeMusicPage = lazyRouteComponent(
  () => import('@/features/music/music-page'),
  'MakeMusicPage',
);
const MusicGalleryPage = lazyRouteComponent(
  () => import('@/features/music/music-page'),
  'MusicGalleryPage',
);
const ToolsPage = lazyRouteComponent(() => import('@/features/tools/tools-page'), 'ToolsPage');
const IntegrationsPage = lazyRouteComponent(
  () => import('@/features/integrations/integrations-page'),
  'IntegrationsPage',
);
const ApiActivityPage = lazyRouteComponent(
  () => import('@/features/api-activity/api-activity-page'),
  'ApiActivityPage',
);
const IntegrationDetailPage = lazyRouteComponent(
  () => import('@/features/integrations/integration-detail-page'),
  'IntegrationDetailPage',
);
const SettingsPage = lazyRouteComponent(
  () => import('@/features/settings/settings-page'),
  'SettingsPage',
);
const ProPage = lazyRouteComponent(() => import('@/features/pro/pro-page'), 'ProPage');
const SavedVoicesPage = lazyRouteComponent(
  () => import('@/features/clone/saved-voices-page'),
  'SavedVoicesPage',
);

export const PAGES = [
  HomePage,
  ClonePage,
  SpeechPage,
  DubPage,
  StoriesPage,
  AudiobookPage,
  DesignPage,
  SavedVoicesPage,
  TranscriptionsPage,
  ProjectsPage,
  BatchPage,
  GalleryPage,
  WorkflowsPage,
  CallsPage,
  MakeMusicPage,
  MusicGalleryPage,
  ToolsPage,
  IntegrationsPage,
  IntegrationDetailPage,
  ApiActivityPage,
  SettingsPage,
  ProPage,
];

/**
 * Loads every page's code, one module per idle period, so the first visit to a
 * page renders at once instead of waiting on its chunk. A failed load is left
 * for the visit itself, which retries and reports through the route.
 */
let preloading = false;
export function preloadPagesWhenIdle(pages: readonly { preload?: () => unknown }[] = PAGES) {
  if (preloading) return;
  preloading = true;
  let index = 0;
  const idle = (run: () => void) =>
    typeof requestIdleCallback === 'function'
      ? requestIdleCallback(run, { timeout: 4000 })
      : window.setTimeout(run, 200);
  const next = () => {
    const page = pages[index++];
    if (!page) return;
    Promise.resolve(page.preload?.())
      .catch(() => undefined)
      .finally(() => idle(next));
  };
  idle(next);
}

export const rootRoute = createRootRoute({ component: AppShell });

export const indexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  component: HomePage,
});

export const savedVoicesRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/personas',
  component: SavedVoicesPage,
});

export const cloneRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/clone',
  component: ClonePage,
});

export const speechRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/speech',
  component: SpeechPage,
});

export const settingsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings',
  beforeLoad: () => {
    throw redirect({ to: readLastSettingsRoute() });
  },
});

export const appearanceRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/appearance',
  component: SettingsPage,
});
export const generalRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/general',
  component: SettingsPage,
});

export const modelsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/models',
  component: SettingsPage,
});
export const modelFamilyRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/models/$family',
  component: SettingsPage,
});

export const catchAllRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '$',
  // Dev builds only: #/dev/snag shows the page error card, to preview it.
  beforeLoad: ({ location }) => {
    if (import.meta.env.DEV && location.pathname === '/dev/snag')
      throw new Error('Test snag from #/dev/snag (dev builds only)');
  },
  component: NotFoundPage,
});

export const transcriptionsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/transcriptions',
  component: TranscriptionsPage,
});

export const designRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/design',
  component: DesignPage,
});

export const dubRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/dub',
  component: DubPage,
});

export const logsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/logs',
  component: SettingsPage,
});

export const galleryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/gallery',
  component: GalleryPage,
});

export const batchRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/batch',
  component: BatchPage,
});
export const callsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/calls',
  component: CallsPage,
});
export const workflowsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/workflows',
  component: WorkflowsPage,
});
export const makeMusicRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/music/create',
  component: MakeMusicPage,
});
export const musicGalleryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/music/gallery',
  component: MusicGalleryPage,
});
export const toolsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/tools',
  validateSearch: (search: Record<string, unknown>): { tool?: ToolId } => {
    const tool = cards.find((card) => card.id === search.tool);
    return tool ? { tool: tool.id } : {};
  },
  component: ToolsPage,
});
export const integrationsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/integrations',
  component: IntegrationsPage,
});
export const apiActivityRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/api-activity',
  component: ApiActivityPage,
});
export const integrationDetailRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/integrations/$slug',
  component: IntegrationDetailPage,
});
export const mediaRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/media',
  component: SettingsPage,
});
export const pronunciationRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/pronunciation',
  component: SettingsPage,
});
export const projectsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/projects',
  validateSearch: (search: Record<string, unknown>): { q?: string } => ({
    q: typeof search.q === 'string' ? search.q : undefined,
  }),
  component: ProjectsPage,
});
export const storiesRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/stories',
  component: StoriesPage,
});
export const audiobookRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/audiobook',
  component: AudiobookPage,
});
export const networkRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/network',
  component: SettingsPage,
});
export const sharingRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/sharing',
  component: SettingsPage,
});
export const credentialsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/credentials',
  component: SettingsPage,
});
export const performanceRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/performance',
  component: SettingsPage,
});
export const usageRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/usage',
  component: SettingsPage,
});
export const accountRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/account',
  component: SettingsPage,
});
export const privacyRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/privacy',
  component: SettingsPage,
});
export const permissionsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/permissions',
  component: SettingsPage,
});
export const storageRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/storage',
  component: SettingsPage,
});
export const supportRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/support',
  validateSearch: (search: Record<string, unknown>): { compare?: boolean } => ({
    compare: search.compare === true || search.compare === 'true' ? true : undefined,
  }),
  beforeLoad: ({ search }) => {
    if (search.compare) throw redirect({ to: '/pro' });
  },
  component: SettingsPage,
});
export const proRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/pro',
  component: ProPage,
});
export const updatesRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/updates',
  component: SettingsPage,
});
export const openApiRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/openapi',
  component: SettingsPage,
});
export const aboutRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/about',
  component: SettingsPage,
});
export const diagnosticsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings/diagnostics',
  component: SettingsPage,
});
export const routeTree = rootRoute.addChildren([
  aboutRoute,
  diagnosticsRoute,
  openApiRoute,
  updatesRoute,
  supportRoute,
  proRoute,
  storageRoute,
  privacyRoute,
  accountRoute,
  permissionsRoute,
  performanceRoute,
  usageRoute,
  networkRoute,
  sharingRoute,
  credentialsRoute,
  storiesRoute,
  audiobookRoute,
  projectsRoute,
  indexRoute,
  cloneRoute,
  speechRoute,
  savedVoicesRoute,
  pronunciationRoute,
  mediaRoute,
  makeMusicRoute,
  musicGalleryRoute,
  toolsRoute,
  callsRoute,
  workflowsRoute,
  integrationsRoute,
  apiActivityRoute,
  integrationDetailRoute,
  batchRoute,
  galleryRoute,
  logsRoute,
  dubRoute,
  designRoute,
  transcriptionsRoute,
  settingsRoute,
  appearanceRoute,
  generalRoute,
  modelsRoute,
  modelFamilyRoute,
  catchAllRoute,
]);
