import type { Component } from 'svelte';
import { activityPath } from './api/index';
import {
  Activity,
  Bell,
  ChartNoAxesCombined,
  Clock3,
  Code2,
  Database,
  FileBarChart,
  GitGraph,
  LayoutDashboard,
  Search,
  Settings2,
  ShieldCheck,
  Tags,
  Timer,
} from '@lucide/svelte';

export interface NavigationItem {
  href: string;
  label: string;
  icon: Component;
}

export interface NavigationGroup {
  label: string;
  items: NavigationItem[];
}

export const navigationGroups: NavigationGroup[] = [
  {
    label: 'Рабочее пространство',
    items: [
      { href: '/home', label: 'Обзор', icon: LayoutDashboard },
      {
        href: activityPath,
        label: 'Активность',
        icon: Activity,
      },
      { href: '/timeline', label: 'Лента событий', icon: Clock3 },
      { href: '/buckets', label: 'Buckets', icon: Database },
    ],
  },
  {
    label: 'Аналитика',
    items: [
      { href: '/trends', label: 'Тренды', icon: ChartNoAxesCombined },
      { href: '/report', label: 'Отчёты', icon: FileBarChart },
      { href: '/work-report', label: 'Рабочий отчёт', icon: FileBarChart },
      { href: '/billing', label: 'Billing', icon: ShieldCheck },
    ],
  },
  {
    label: 'Инструменты',
    items: [
      { href: '/query', label: 'Query explorer', icon: Code2 },
      { href: '/alerts', label: 'Уведомления', icon: Bell },
      { href: '/timespiral', label: 'Timespiral', icon: Clock3 },
      { href: '/stopwatch', label: 'Секундомер', icon: Timer },
      { href: '/search', label: 'Поиск', icon: Search },
      { href: '/graph', label: 'Граф', icon: GitGraph },
      { href: '/analysis/activity', label: 'Анализ активности', icon: ChartNoAxesCombined },
      { href: '/dev', label: 'Разработка', icon: Code2 },
    ],
  },
  {
    label: 'Система',
    items: [
      { href: '/settings', label: 'Настройки', icon: Settings2 },
      { href: '/category-builder', label: 'Редактор категорий', icon: Tags },
    ],
  },
];

export const settingsGroups = [
  { id: 'general', label: 'Общие' },
  { id: 'appearance', label: 'Внешний вид' },
  { id: 'categorization', label: 'Категоризация' },
  { id: 'privacy', label: 'Приватность' },
  { id: 'developer', label: 'Разработка' },
  { id: 'notifications', label: 'Уведомления' },
] as const;
