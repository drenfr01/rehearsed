import { Routes } from '@angular/router';
import { authGuard } from './core/services/auth-guard';

export const routes: Routes = [
  {
    path: '',
    loadComponent: () => import('./features/login/login.component').then((m) => m.Login),
  },
  {
    path: 'register',
    loadComponent: () => import('./features/register/register.component').then((m) => m.Register),
  },
  {
    path: 'app',
    canMatch: [authGuard],
    children: [
      {
        path: 'scenario-selection',
        loadComponent: () =>
          import('./features/scenario-selection/scenario-selection').then(
            (m) => m.ScenarioSelection,
          ),
      },
      {
        path: 'scenario-overview',
        loadComponent: () =>
          import('./features/scenario-overview/scenario-overview').then((m) => m.ScenarioOverview),
      },
      {
        path: 'classroom',
        loadComponent: () => import('./features/classroom/classroom').then((m) => m.Classroom),
      },
      {
        path: 'scenario-feedback',
        loadComponent: () =>
          import('./features/scenario-feedback/scenario-feedback').then((m) => m.ScenarioFeedback),
      },
      {
        path: 'one-on-one-setup',
        loadComponent: () =>
          import('./features/one-on-one-setup/one-on-one-setup').then((m) => m.OneOnOneSetup),
      },
      {
        path: 'one-on-one',
        loadComponent: () =>
          import('./features/one-on-one-conversation/one-on-one-conversation').then(
            (m) => m.OneOnOneConversation,
          ),
      },
      // User Content Routes
      {
        path: 'my-content',
        loadComponent: () =>
          import('./features/user-content/user-content').then((m) => m.UserContent),
      },
      {
        path: 'my-content/scenarios',
        loadComponent: () =>
          import('./features/user-scenarios/user-scenarios').then((m) => m.UserScenarios),
      },
      {
        path: 'my-content/agents',
        loadComponent: () => import('./features/user-agents/user-agents').then((m) => m.UserAgents),
      },
      {
        path: 'my-content/personalities',
        loadComponent: () =>
          import('./features/user-personalities/user-personalities').then(
            (m) => m.UserPersonalities,
          ),
      },
      {
        path: 'my-content/feedback',
        loadComponent: () =>
          import('./features/user-feedback/user-feedback').then((m) => m.UserFeedback),
      },
      // Admin Routes
      {
        path: 'admin',
        loadComponent: () => import('./features/admin/admin').then((m) => m.Admin),
      },
      {
        path: 'admin/agent-personalities',
        loadComponent: () =>
          import('./features/admin-agent-personalities/admin-agent-personalities').then(
            (m) => m.AdminAgentPersonalities,
          ),
      },
      {
        path: 'admin/voices',
        loadComponent: () =>
          import('./features/admin-voices/admin-voices').then((m) => m.AdminVoices),
      },
      {
        path: 'admin/agents',
        loadComponent: () =>
          import('./features/admin-agents/admin-agents').then((m) => m.AdminAgents),
      },
      {
        path: 'admin/scenarios',
        loadComponent: () =>
          import('./features/admin-scenarios/admin-scenarios').then((m) => m.AdminScenarios),
      },
      {
        path: 'admin/feedback',
        loadComponent: () =>
          import('./features/admin-feedback/admin-feedback').then((m) => m.AdminFeedback),
      },
      {
        path: 'admin/app-config',
        loadComponent: () =>
          import('./features/admin-app-config/admin-app-config').then((m) => m.AdminAppConfig),
      },
    ],
  },
];
