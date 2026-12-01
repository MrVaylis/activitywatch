import type { ActivityEvent, BucketMetadata, ServerInfo, SettingsMap } from './types';

export const fixtureProfileId = 'synthetic-profile';

export const fixtureInfo: ServerInfo = {
  version: 'fixture-0.1.0',
  testing: true,
  hostname: 'fixture-host',
};

export const fixtureBuckets: Record<string, BucketMetadata> = {
  'fixture-window': {
    id: 'fixture-window',
    type: 'currentwindow',
    client: 'aw-watcher-window',
    hostname: 'fixture-host',
    created: '2024-11-04T08:00:00Z',
    name: 'Synthetic window activity',
    data: { source: 'fixture', privacy: 'synthetic' },
    last_updated: '2024-11-04T12:00:00Z',
  },
  'fixture-afk': {
    id: 'fixture-afk',
    type: 'afkstatus',
    client: 'aw-watcher-afk',
    hostname: 'fixture-host',
    created: '2024-11-04T08:00:00Z',
    name: 'Synthetic AFK state',
    data: { source: 'fixture', privacy: 'synthetic' },
    last_updated: '2024-11-04T12:00:00Z',
  },
  'fixture-web': {
    id: 'fixture-web',
    type: 'web.tab.current',
    client: 'aw-watcher-web',
    hostname: 'fixture-host',
    created: '2024-11-04T08:00:00Z',
    name: 'Synthetic browser activity',
    data: { source: 'fixture', domain: 'example.invalid' },
    last_updated: '2024-11-04T12:00:00Z',
  },
  'fixture-window-b': {
    id: 'fixture-window-b',
    type: 'currentwindow',
    client: 'aw-watcher-window',
    hostname: 'fixture-b',
    created: '2024-11-04T08:00:00Z',
    name: 'Synthetic second device',
    data: { source: 'fixture', privacy: 'synthetic' },
    last_updated: '2024-11-04T12:00:00Z',
  },
  'fixture-empty': {
    id: 'fixture-empty',
    type: 'currentwindow',
    client: 'aw-watcher-window',
    hostname: 'fixture-empty',
    created: '2024-11-04T08:00:00Z',
    name: 'Synthetic empty source',
    data: { source: 'fixture', privacy: 'synthetic' },
  },
};

export const fixtureEvents: ActivityEvent[] = [
  {
    id: 1,
    timestamp: '2024-11-04T09:00:00Z',
    duration: 3600,
    data: { app: 'Code editor', title: 'project-alpha.ts', category: 'Development' },
  },
  {
    id: 2,
    timestamp: '2024-11-04T10:00:00Z',
    duration: 1800,
    data: { app: 'Browser', title: 'docs.example.invalid', category: 'Research' },
  },
  {
    id: 3,
    timestamp: '2024-11-04T10:30:00Z',
    duration: 1800,
    data: { app: 'Terminal', title: 'local build task', category: 'Development' },
  },
  {
    id: 4,
    timestamp: '2024-11-04T11:00:00Z',
    duration: 1800,
    data: { app: 'Documentation', title: 'API reference', category: 'Research' },
  },
];

export const fixtureSettings: SettingsMap = {
  theme: 'light',
  landingpage: '/home',
  devmode: false,
  fixture: true,
};

export const fixtureEventsByBucket: Record<string, ActivityEvent[]> = {
  'fixture-window': fixtureEvents,
  'fixture-afk': [
    { id: 1, timestamp: '2024-11-04T10:15:00Z', duration: 600, data: { status: 'afk' } },
    { id: 2, timestamp: '2024-11-04T10:25:00Z', duration: 2100, data: { status: 'not-afk' } },
  ],
  'fixture-web': [
    {
      id: 1,
      timestamp: '2024-11-04T10:00:00Z',
      duration: 1800,
      data: {
        url: 'https://docs.example.invalid/',
        title: 'Тест, "reference"',
        category: 'Research',
      },
    },
  ],
  'fixture-window-b': [
    {
      id: 1,
      timestamp: '2024-11-04T09:30:00Z',
      duration: 1800,
      data: { app: 'Editor B', title: 'fixture-b.ts', category: 'Development' },
    },
  ],
  'fixture-empty': [],
};
