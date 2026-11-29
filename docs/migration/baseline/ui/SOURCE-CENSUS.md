# M0.3 — обратный индекс исходников UI

Checkout: `aw-server/aw-webui` @ `90e1dc6ce30a3188ff0296162f1ac66287e88a6b`. Пути ниже относительно `src/`. Основная матрица: [UI.md](../UI.md). Числовые суффиксы в таблицах относятся к `M03-UI-Cnnn` (диапазоны включительные).

## Маршруты (26 записей)

| Строка route.ts | Path / redirect | Case |
|---:|---|---|
| 34 | `/` | 002 |
| 39 | `/home` | 011–014 |
| 41 | `/activity/:host/:periodLength?/:date?` | 015–031,204,205 |
| 46 | `view/:view_id?` | 016,032–040 |
| 55 | `empty child → view/` | 015 |
| 60 | `/buckets` | 062–068,185,186,207,209 |
| 61 | `/buckets/:id` | 069–075 |
| 62 | `/timeline` | 076–085,187,207 |
| 63 | `/trends` | 086–089 |
| 64 | `/trends/:host` | 086–089 |
| 65 | `/report` | 092–095 |
| 66 | `/query` | 096–103 |
| 67 | `/alerts` | 107–110 |
| 68 | `/timespiral` | 106 |
| 69 | `/settings` | 131,132 |
| 70 | `/category-builder` | 162–168 |
| 72 | `/settings/category-builder → /category-builder` | 162 |
| 77 | `/settings/:group(general/appearance/categorization/privacy/developer/notifications)` | 131–179 |
| 81 | `/stopwatch` | 111–116 |
| 82 | `/work-report` | 117–120 |
| 83 | `/billing` | 121–124 |
| 84 | `/analysis/activity` | 125–130 |
| 85 | `/search` | 090,091,102,103 |
| 86 | `/graph` | 104,105,206 |
| 87 | `/dev` | 180 |
| 90 | `*` | 181 |

## Файлы и маркеры взаимодействия

Независимый проход по tracked Vue-файлам и TypeScript-исходникам. Всего 78 Vue, 7 TS с маркерами, 428 + 17 = 445 строк после включения 21 статического `to=`. Из них 443 относятся к Vue и TS-визуализациям, ещё 2 — к вспомогательным theme/tooltip (селектор CSS и генерация ссылки). Столбец Case — кандидаты по семантике файла; он не утверждает взаимно однозначное соответствие каждого маркера сценарию. `-` означает отсутствие совпадений с регулярным выражением, а не отсутствие функций. Для семантической проверки использовать основную матрицу и исходный код.

Выражение Python regex: `@(click|change|submit|input|select|update|dblclick|keyup|keydown|ok|hide|show|shown|hidden|dismissed|deleted|save|delete|new|onTypeChange|onRemove)|v-model|v-on:|:to=|(?<![:\w-])to=|href=|v-b-modal|\.on\(`.

| Source | Строки маркеров | Case (кандидаты) |
|---|---|---|
| `App.vue` | - | 001,006,142,143 |
| `components/BucketMerge.vue` | 11,18,36 | 185,209 |
| `components/BucketValidate.vue` | 11 | 186,209 |
| `components/CategoryEditModal.vue` | 3,6,8,15,18,21,33,39,53,56,61,65,77 | 156,157 |
| `components/CategoryEditTree.vue` | 5,25,27,34 | 154,155 |
| `components/ColorPicker.vue` | 5,7,11,13,17 | 156 |
| `components/DevOnly.vue` | 5 | 005,185,186,187,207 |
| `components/ErrorBoundary.vue` | 3 | 006,208 |
| `components/EventEditor.vue` | 5,21,24,39,40,41,47,60,64,67 | 071,072,073,074,114,115 |
| `components/Footer.vue` | 5,19,22,25,29,32,35,38 | 011 |
| `components/Header.vue` | 6,22,28,32,37,48,51,54,57,60,63,66,69,72,75,78,82,86,108,109,119,120,131,149,161 | 003,004,005,189,195,196,197,198 |
| `components/InputDate.vue` | 29 | 017,182 |
| `components/InputTimeInterval.vue` | 20,21,37,38,43,47,51,55,61,69,74,79,84,89,94 | 070,076,182,183 |
| `components/NewReleaseNotification.vue` | 6,7,9,13,14 | 008 |
| `components/NoticeBell.vue` | 8 | 007 |
| `components/NoticeHost.vue` | 6,14 | 007 |
| `components/QueryOptions.vue` | 4,8,10,12 | 090,093,104,105,162,184 |
| `components/SelectCategories.vue` | 4 | 092,184 |
| `components/SelectCategoriesOrPattern.vue` | 6,12,13 | 092,184 |
| `components/SelectableEventView.vue` | 4,19 | 102,103 |
| `components/SelectableVisualization.vue` | 10,12,24,43,107 | 028,033,034,035,040,041,042,043,044,045,046,047,048,049,050,051,052,053,054,055,056,057,058,059,060 |
| `components/StopwatchEntry.vue` | 15,18,21,24 | 112,113,114,115 |
| `components/UncategorizedNotification.vue` | 3,7,15 | 061 |
| `components/UserSatisfactionPoll.vue` | 4,10,15,17,20,27,31,33,35,37,39,42,46,48 | 009,010 |
| `components/WatcherLivenessBanner.vue` | 9,14 | 023 |
| `views/AISummaryView.vue` | 11,15,19,25,34,38,40,51,54,60,63,77 | 125,126,127,128,129,130 |
| `views/Alerts.vue` | 19,31,32,42,44,48,51 | 107,108,109,110 |
| `views/BillingView.vue` | 8,13,19,28,31,64 | 121,122,123,124 |
| `views/Bucket.vue` | 10,14,41,48 | 069,070 |
| `views/Buckets.vue` | 10,48,59,71,74,78,95,97,100,119,121,133,135,138,148,155,161 | 062,063,064,065,066,067,068,185,186,199,200,201,207 |
| `views/Dev.vue` | - | 180 |
| `views/Graph.vue` | 15,19,23,29,37,56 | 104,105 |
| `views/Home.vue` | 6,8,9,18,25,27,40,43,46,48,51,57,61,62,63,64,67,75,76,77,78,79,80,81,87,89,98 | 011,012,013,014 |
| `views/NotFound.vue` | - | 181 |
| `views/QueryExplorer.vue` | 6,20,26,27,28,35,38,41,44,53,60,61,67,72,79,80,86 | 096,097,098,099,100,101,102,103 |
| `views/Report.vue` | 13,15,21,29,48,50,72 | 092,093,094,095,102,103 |
| `views/Search.vue` | 9,11,17,25,51,60 | 090,091,102,103 |
| `views/Stopwatch.vue` | 21,24,27,32,38,48,53,63,66 | 111,112,113,114,115,116 |
| `views/Timeline.vue` | 10,12,27,34,41,58,64,70,76,82,87,109 | 076,077,078,079,080,081,082,083,084,187,207 |
| `views/TimespiralView.vue` | 10 | 106 |
| `views/Trends.vue` | 11,20,26,37,72 | 086,087,088,089 |
| `views/WorkReport.vue` | 8,17,26,34,45,48,51,54 | 117,118,119,120 |
| `views/activity/Activity.vue` | 25,44,58,68,70,91,95,111,112,130,148,157,166,179,198,203,214,222,232,241,248,251,264,273,277,282,290,307,315,323,330,334,336,342 | 015,016,017,018,019,020,021,022,023,024,025,026,027,028,029,030,031,204,205 |
| `views/activity/ActivityView.vue` | 6,13,18,21,27,30,34,37,41,53,61,64,68,73 | 016,032,033,034,035,036,037,038,039,040 |
| `views/settings/ActivePatternSettings.vue` | 16 | 161 |
| `views/settings/AwNotifySettings.vue` | 7,17,19,28,43,46,60,67,68,71 | 175,176,177,178,179 |
| `views/settings/CategorizationSettings.vue` | 7,9,15,16,26,32,44,53,58,59,66,68,73,77,80,90,96,102,109,112,113,118,123,129,130 | 146,147,148,149,150,151,152,153,154,158,159,160 |
| `views/settings/CategoryBuilder.vue` | 20,27,37,43,57,59,61,63,81,86,89,93,97,98,100,101,107,110 | 162,163,164,165,166,167,168 |
| `views/settings/ColorSettings.vue` | 8 | 145 |
| `views/settings/DaystartSettings.vue` | 7,15 | 134,135 |
| `views/settings/DeveloperSettings.vue` | 9,17,25 | 172,173,174 |
| `views/settings/LandingPageSettings.vue` | 7 | 002,138 |
| `views/settings/LanguageSettings.vue` | 7,16 | 133 |
| `views/settings/LayoutSettings.vue` | 2,8,12,15,19 | 143,144 |
| `views/settings/PrivacyFilterSettings.vue` | 7,9,28 | 169,170,171 |
| `views/settings/ReleaseNotificationSettings.vue` | 7 | 141 |
| `views/settings/Settings.vue` | 12 | 131,132 |
| `views/settings/SupporterSettings.vue` | 7 | 013,140 |
| `views/settings/Theme.vue` | 12,66 | 142 |
| `views/settings/TimelineDurationSettings.vue` | 7,20 | 136,137 |
| `views/settings/UncategorizedHintSettings.vue` | 7,14,19 | 139 |
| `visualizations/Calendar.vue` | 5,9,12,16 | 187 |
| `visualizations/CategoryTree.vue` | 3,25 | 051 |
| `visualizations/CustomVisualization.vue` | - | 040 |
| `visualizations/EventList.vue` | 8,15,35,39 | 071,075,102 |
| `visualizations/ForceGraph.vue` | 189,279 | 104,206 |
| `visualizations/PeriodUsage.vue` | - | 029 |
| `visualizations/Score.vue` | - | 056 |
| `visualizations/Summary.vue` | 6,9 | 041,042,043,044,045,046,047,048,049,050,057,102 |
| `visualizations/SunburstCategories.vue` | - | 052 |
| `visualizations/SunburstClock.vue` | - | 054 |
| `visualizations/TimelineBarChart.vue` | - | 053 |
| `visualizations/TimelineEventList.vue` | 27 | 083 |
| `visualizations/TimelineInspect.vue` | - | 188 |
| `visualizations/TimelineSimple.vue` | - | 188 |
| `visualizations/Timespiral.vue` | - | 106 |
| `visualizations/TopBucketData.vue` | 7,19,25 | 058,059 |
| `visualizations/VisTimeline.vue` | 3,10,262,263 | 055,071,085,102 |
| `visualizations/periodusage.ts` | 115,118,121 | 029 |
| `visualizations/summary.ts` | 142,149 | 041 |
| `visualizations/sunburst-clock.ts` | 169,177,178,367,368,371 | 054 |
| `visualizations/timeline-simple.ts` | 75,79 | 188 |
| `visualizations/timeline.ts` | 123,127 | 188 |
| `util/theme.ts` | 11 | 142 |
| `util/tooltip.ts` | 14 | 041,071,085 |
