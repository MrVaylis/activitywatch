// Generated from aw-contracts/schema.json. Do not edit manually.
// Structural wire types; not runtime validators. Integer precision and route semantics need separate checks.
export type JsonValue = null | boolean | number | string | JsonValue[] | { [key: string]: JsonValue };

type Bucket__BucketMetadata = { "end"?: (string | null); "start"?: (string | null); };
type Bucket__Event = { "data": Record<string, JsonValue>; "duration"?: number; "id"?: (number | null); "timestamp": string; };
type Bucket__Try_aw_models__event__Event_ = Bucket__Event;
export type Bucket = { "client": string; "created"?: (string | null); "data"?: Record<string, JsonValue>; "events"?: (Array<Bucket__Try_aw_models__event__Event_> | null); "hostname": string; "id"?: string; "last_updated"?: (string | null); readonly "metadata"?: (Bucket__BucketMetadata); "type": string; };

export type BucketMetadata = { "end"?: (string | null); "start"?: (string | null); };

type BucketsExport__Bucket = { "client": string; "created"?: (string | null); "data"?: Record<string, JsonValue>; "events"?: (Array<BucketsExport__Try_aw_models__event__Event_> | null); "hostname": string; "id"?: string; "last_updated"?: (string | null); readonly "metadata"?: (BucketsExport__BucketMetadata); "type": string; };
type BucketsExport__BucketMetadata = { "end"?: (string | null); "start"?: (string | null); };
type BucketsExport__Event = { "data": Record<string, JsonValue>; "duration"?: number; "id"?: (number | null); "timestamp": string; };
type BucketsExport__Try_aw_models__event__Event_ = BucketsExport__Event;
export type BucketsExport = { "buckets": Record<string, BucketsExport__Bucket>; };

export type Event = { "data": Record<string, JsonValue>; "duration"?: number; "id"?: (number | null); "timestamp": string; };

export type Info = { "device_id": string; "hostname": string; "profile"?: string; "testing": boolean; "version": string; };

export type Query = { "query": Array<string>; "timeperiods": Array<string>; };

type Settings__Class = { "data"?: (Settings__ClassData | null); "id": number; "name": Array<string>; "rule": Settings__ClassRule; };
type Settings__ClassData = { "color"?: (string | null); "score"?: (number | null); };
type Settings__ClassRule = { "ignore_case"?: (boolean | null); "regex"?: (string | null); "type": string; };
type Settings__NewReleaseCheckData = { "how_often_to_check": number; "is_enabled": boolean; "next_check_time": string; "times_checked": number; };
type Settings__UserSatisfactionPollData = { "is_enabled": boolean; "next_poll_time": string; "times_poll_is_shown": number; };
type Settings__View = { "elements": Array<Settings__ViewElement>; "id": string; "name": string; };
type Settings__ViewElement = { "size": number; "type": string; };
export type Settings = { "always_active_pattern": string; "classes": Array<Settings__Class>; "devmode": boolean; "duration_default": number; "initial_timestamp": string; "landing_page": string; "new_release_check_data": Settings__NewReleaseCheckData; "request_timeout": number; "start_of_day": string; "start_of_week": string; "theme": string; "use_color_fallback": boolean; "user_satisfaction_poll_data": Settings__UserSatisfactionPollData; "views": Array<Settings__View>; };
