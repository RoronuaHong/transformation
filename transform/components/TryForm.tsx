"use client";

import Link from "next/link";
import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import {
  cloneSourceMedia,
  defaultSourceMedia,
  TrySourceMediaCard,
  type ClipRow,
  type SourceMediaState,
} from "@/components/TrySourceMedia";
import { fillCopy, type TryCopy } from "@/lib/copy";
import { DEFAULT_TOPIC } from "@/lib/site-config";
import {
  composeTryStages,
  resolveTryIntent,
  type FrameOptsLike,
  type TryIntentKind,
} from "@/lib/try-intent";
import { formatBatchJobLabel } from "@/lib/batch-job-label";
import { parseUrlLines, type UrlProbeResult } from "@/lib/try-urls";
import { tryApiBase } from "@/lib/api-base";
import type { Locale, SubtitleLocale } from "@/lib/locales";
import { localePath, subtitleLangs, subtitleLangName } from "@/lib/locales";
import {
  DehardsubConfirmModal,
  type DhBox,
  type DhDynamic,
} from "@/components/DehardsubConfirmModal";

/** Same-origin proxy — avoids browser extensions blocking cross-origin :8901 fetch. */
const API = tryApiBase();

/** 后端可能返回绝对路径，勿无条件拼 API base（否则变成 /ops-apihttps://…）。 */
function assetHref(url: string): string {
  return /^https?:\/\//i.test(url) ? url : `${API}${url}`;
}

function isFetchNetworkError(e: unknown): boolean {
  if (!(e instanceof Error)) return false;
  const m = e.message.toLowerCase();
  return (
    e.name === "TypeError" ||
    m.includes("failed to fetch") ||
    m.includes("networkerror") ||
    m.includes("load failed")
  );
}

type Progress = {
  percent: number;
  stage: string;
  detail?: string | null;
  active?: boolean;
  stale?: boolean;
  updated_sec_ago?: number | null;
  /** Seconds remaining (server hint); UI may recompute from created_at. */
  eta_sec?: number | null;
};

type Poll = {
  job_id: number;
  status: string;
  error?: string | null;
  path?: string;
  title?: string;
  platform?: string;
  video_id?: string;
  created_at?: number;
  updated_at?: number;
  busy?: boolean;
  paused?: boolean;
  active_job_id?: number | null;
  active_job_ids?: { content?: number[]; media?: number[] };
  waiting_for_depends_on?: boolean;
  lane_full?: boolean;
  blocked_on?: string | null;
  schedule?: {
    lane?: string;
    lane_full?: boolean;
    blocked_on?: string | null;
    waiting_for_depends_on?: boolean;
  };
  progress?: Progress;
  queue_position?: number;
  queue_ahead?: {
    job_id: number;
    title?: string;
    progress?: Progress;
  };
  cached?: boolean;
  duration_sec?: number | null;
  workflow?: string;
  lane?: string;
  pack_id?: string;
  pack_zip_url?: string | null;
  steps_summary?: {
    total: number;
    done: number;
    label?: string;
    failed_keys?: string[];
    review_keys?: string[];
  };
  pack_tasks?: {
    job_id: number;
    workflow: string;
    status: string;
    error?: string | null;
    input_from?: string | null;
    depends_on?: string[];
    steps_summary?: {
      total: number;
      done: number;
      label?: string;
      failed_keys?: string[];
      review_keys?: string[];
    };
    progress?: Progress;
    download_url?: string | null;
    pack_zip_url?: string | null;
    products?: Array<{
      name: string;
      kind: string;
      rel: string;
      bytes?: number | null;
      url?: string | null;
    }>;
  }[];
  artifacts?: Array<{
    key: string;
    label: string;
    path: string;
    bytes?: number | null;
  }>;
  input_from?: string | null;
  depends_on?: string[];
  derived?: {
    dehardsub?: string;
    deblur?: string;
    enhance?: string;
    compress?: string;
    concat?: string;
    remix?: string;
    remix_cues?: string;
    remix_vtt?: string;
    publish?: string;
  };
  frame_opts?: {
    frames?: string;
    gif_sec?: number;
    gif_ranges?: { start: number; end: number }[];
    clips?: { start: number; end: number }[];
  };
};

type HistoryJob = {
  job_id: number;
  status: string;
  workflow: string;
  title: string;
  platform: string;
  video_id: string;
  pack_id?: string | null;
  priority: string;
  path?: string | null;
  error?: string | null;
  updated_at: number;
  created_at: number;
  updated_sec_ago: number;
  progress?: Progress;
};

type BatchJobView = {
  job_id: number;
  label: string;
  status: string;
  path?: string;
  title?: string;
  platform?: string;
  video_id?: string;
  pack_id?: string | null;
  workflow?: string;
  lane?: string;
  error?: string | null;
  progress?: Progress;
  created_at?: number;
  updated_at?: number;
};

/** 已完成条目统一视图：合并 history（终态）与会话内已终态的 batchJobs。 */
type DoneJobView = {
  job_id: number;
  label: string;
  status: string;
  title?: string;
  workflow?: string;
  priority?: string;
  platform?: string;
  video_id?: string;
  pack_id?: string | null;
  path?: string;
  error?: string | null;
  updated_sec_ago?: number;
  progress?: Progress;
};

/** 同一来源视频下的所有终态任务聚成一个合集。 */
type DoneJobGroup = {
  key: string;
  label: string;
  source: string;
  jobs: DoneJobView[];
};

/** 进行中同样按来源视频合集；展开后才看到各 workflow。 */
type ActiveJobGroup = {
  key: string;
  label: string;
  source: string;
  jobs: BatchJobView[];
};

function jobGroupKey(j: {
  pack_id?: string | null;
  platform?: string;
  video_id?: string;
  label: string;
}): string {
  if (j.pack_id) return `pack:${j.pack_id}`;
  if (j.video_id) return `${j.platform || ""}:${j.video_id}`;
  return `label:${j.label}`;
}

function groupLeadJob(jobs: BatchJobView[]): BatchJobView | undefined {
  return (
    jobs.find((j) => j.status === "processing") ||
    jobs.find((j) => j.status === "pending") ||
    jobs[0]
  );
}

const GIF_SEGMENT_MAX = 20;
/** Fallback max when video length is unknown (prevents absurd inputs). */
const CLIP_FALLBACK_MAX = 6 * 60 * 60;
/** Must stay aligned with normalize_frame_opts / attach_video_range_clips. */
const CLIP_SEGMENT_MAX = 60;

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function sourceKeyUrl(url: string) {
  return `url:${url}`;
}

function sourceKeyFile(file: File) {
  return `file:${file.name}:${file.size}:${file.lastModified}`;
}

function readFileDuration(file: File): Promise<number | null> {
  return new Promise((resolve) => {
    const obj = URL.createObjectURL(file);
    const el = document.createElement("video");
    el.preload = "metadata";
    el.onloadedmetadata = () => {
      const d = el.duration;
      URL.revokeObjectURL(obj);
      resolve(Number.isFinite(d) && d > 0 ? d : null);
    };
    el.onerror = () => {
      URL.revokeObjectURL(obj);
      resolve(null);
    };
    el.src = obj;
  });
}

function clipLimit(videoDur: number | null) {
  return videoDur != null && videoDur > 0 ? videoDur : CLIP_FALLBACK_MAX;
}

function sanitizeSecInput(raw: string, max: number): string {
  if (raw.trim() === "") return "";
  const n = Number(raw);
  if (!Number.isFinite(n) || n < 0) return "";
  if (n > max) return String(Math.round(max * 10) / 10);
  // Keep reasonable precision; drop scientific / overlong digit strings.
  return String(Math.round(n * 10) / 10);
}

function validateClipRows(
  rows: ClipRow[],
  videoDur: number | null,
  copy: TryCopy,
  opts: { segmentMax: number; tooLongMsg: string }
): string | null {
  const max = clipLimit(videoDur);
  const { segmentMax, tooLongMsg } = opts;
  for (const row of rows) {
    const sRaw = row.start.trim();
    const eRaw = row.end.trim();
    if (!sRaw && !eRaw) continue;
    if (!sRaw || !eRaw) return copy.clipsNeedBoth;
    const start = Number(sRaw);
    const end = Number(eRaw);
    if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end < 0) {
      return copy.clipsInvalidNumber;
    }
    if (end <= start) return copy.clipsEndAfterStart;
    if (end - start > segmentMax) {
      return tooLongMsg.replace("{n}", String(segmentMax));
    }
    if (start > max || end > max) {
      return copy.clipsOverDuration.replace("{n}", String(Math.round(max * 10) / 10));
    }
  }
  return null;
}

const STAGE_KEYS: Record<string, keyof TryCopy> = {
  queued: "stageQueued",
  download: "stageDownload",
  transcribe: "stageTranscribe",
  translate: "stageTranslate",
  notes: "stageNotes",
  localize: "stageLocalize",
  gif: "stageGif",
  dehardsub: "workflowRailDehardsub",
  clips: "workflowRailClips",
  deblur: "workflowRailDeblur",
  enhance: "stageEnhance",
  compress: "stageCompress",
  concat: "stageConcat",
  remix: "stageRemix",
  publish: "stagePublish",
  export: "stageExport",
  done: "stageDone",
  failed: "stageFailed",
  cancelled: "stageCancelled",
};

// Must match subtitle_pipeline/workflows.py WORKFLOW_ORDER (serial handoff).
// Dual-lane runs content∥media; rail + batch list still sort by this order.
const WORKFLOW_ORDER = [
  "translate",
  "notes",
  "dehardsub",
  "clips",
  "frames",
  "concat",
  "deblur",
  "enhance",
  "compress",
  "remix",
  "publish",
] as const;

// Independent-workflow ids → localized rail label. Lets batch-job rows show
// WHICH workflow each queued/processing item is, not just the shared video id.
const WORKFLOW_KEYS: Record<string, keyof TryCopy> = {
  translate: "workflowRailTranslate",
  notes: "workflowRailNotes",
  dehardsub: "workflowRailDehardsub",
  clips: "workflowRailClips",
  frames: "stageGif",
  concat: "workflowRailConcat",
  deblur: "workflowRailDeblur",
  enhance: "workflowRailEnhance",
  compress: "workflowRailCompress",
  remix: "workflowRailRemix",
  publish: "workflowRailPublish",
  all: "workflowRailSource",
};

function workflowLabel(copy: TryCopy, workflow?: string): string {
  if (!workflow) return "";
  const key = WORKFLOW_KEYS[workflow];
  return key ? String(copy[key]) : workflow;
}

function workflowSortIndex(workflow?: string): number {
  if (!workflow) return WORKFLOW_ORDER.length + 1;
  const i = (WORKFLOW_ORDER as readonly string[]).indexOf(workflow);
  return i >= 0 ? i : WORKFLOW_ORDER.length;
}

function sortBatchJobsByWorkflow<T extends { workflow?: string; job_id: number }>(
  jobs: T[]
): T[] {
  return [...jobs].sort((a, b) => {
    const d = workflowSortIndex(a.workflow) - workflowSortIndex(b.workflow);
    return d !== 0 ? d : a.job_id - b.job_id;
  });
}

type JobStep = {
  step_key: string;
  kind?: string;
  lang?: string | null;
  status: string;
  attempts?: number;
  qa_status?: string | null;
  error?: string | null;
};

function isTerminalStatus(status?: string) {
  return (
    status === "done" ||
    status === "published" ||
    status === "partial" ||
    status === "failed" ||
    status === "dead" ||
    status === "cancelled"
  );
}

function isCompletedStatus(status?: string) {
  return status === "done" || status === "published";
}

function canRetryStatus(status?: string) {
  return (
    status === "failed" ||
    status === "dead" ||
    status === "cancelled" ||
    status === "partial"
  );
}

function badgeClass(status?: string) {
  if (status === "processing") return "is-processing";
  if (isCompletedStatus(status)) return "is-done";
  if (status === "partial") return "is-partial";
  if (status === "failed" || status === "dead") return "is-failed";
  if (status === "cancelled") return "is-cancelled";
  return "is-pending";
}

function stageLabel(copy: TryCopy, stage?: string) {
  if (!stage) return copy.statusProcessing;
  const key = STAGE_KEYS[stage];
  return key ? String(copy[key]) : copy.statusProcessing;
}

function jobStatusLabel(copy: TryCopy, status?: string) {
  if (status === "done") return copy.statusDone;
  if (status === "published") return copy.statusPublished;
  if (status === "partial") return copy.statusPartial;
  if (status === "cancelled") return copy.statusCancelled;
  if (status === "failed" || status === "dead") return copy.statusFailed;
  if (status === "processing") return copy.statusProcessing;
  return copy.statusPending;
}

function stepChipMark(step: JobStep): string {
  if (step.status === "done" || step.status === "skipped") {
    return step.qa_status === "needs_review" ? "!" : "✓";
  }
  if (step.status === "failed" || step.status === "partial") return "!";
  if (step.status === "running") return "…";
  return "↻";
}

function stepChipClass(step: JobStep): string {
  if (step.status === "failed") return "is-failed";
  if (step.qa_status === "needs_review" || step.status === "partial") return "is-review";
  if (step.status === "done" || step.status === "skipped") return "is-done";
  if (step.status === "running") return "is-running";
  return "is-queued";
}

/** Client-side: quick hint before server probe. */
function urlNeedsCookies(raw: string): boolean {
  const u = raw.trim().toLowerCase();
  return u.includes("douyin.com") || u.includes("iesdouyin.com") || u.includes("v.douyin.com");
}

function platformDisplay(label: string, locale: Locale): string {
  if (locale === "zh" || locale === "zh-Hant") {
    if (label === "Douyin") return "抖音";
    if (label === "Bilibili") return "B 站";
  }
  return label;
}

const KNOWN_SOURCE_PLATFORMS = new Set(["bilibili", "douyin", "youtube", "hls"]);

/** 后端解析出原始视频标题时直接展示，否则退回队列标签的紧凑格式。 */
function doneJobTitle(j: DoneJobView, locale: Locale): string {
  const raw = (j.title || "").trim();
  if (raw && !/^try:[^:]+:/.test(raw)) return raw;
  return formatBatchJobLabel(j.label, locale);
}

function sourceBadge(j: DoneJobView, locale: Locale): string {
  const raw = (j.title || "").trim();
  if (!j.video_id || !raw || /^try:[^:]+:/.test(raw) || raw.includes(j.video_id)) return "";
  const platform = (j.platform || "").toLowerCase();
  if (!KNOWN_SOURCE_PLATFORMS.has(platform)) return j.video_id;
  return formatBatchJobLabel(`try:${platform}:${j.video_id}`, locale);
}

const GROUP_STATUS_ORDER = [
  "failed",
  "partial",
  "cancelled",
  "processing",
  "pending",
  "done",
  "published",
];

function groupStatusChips(jobs: DoneJobView[], copy: TryCopy) {
  const counts = new Map<string, number>();
  for (const j of jobs) {
    const key = j.status === "dead" ? "failed" : j.status || "pending";
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  return [...counts.entries()]
    .sort(([a], [b]) => {
      const ia = GROUP_STATUS_ORDER.indexOf(a);
      const ib = GROUP_STATUS_ORDER.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
    })
    .map(([status, count]) => ({
      status,
      label: `${jobStatusLabel(copy, status)} ${count}`,
    }));
}

function progressDetail(copy: TryCopy, progress?: Progress) {
  if (!progress?.detail) return null;
  const raw = String(progress.detail).trim();
  // Bare product counts ("2") are not user-facing progress.
  if (/^\d+$/.test(raw)) return null;
  if (progress.stage === "translate" || progress.stage === "localize") {
    const [n, total] = raw.split("/");
    // 仅当 detail 形如 "n/total" 时才按「种语言」渲染。
    if (n && total && /^\d+$/.test(n) && /^\d+$/.test(total)) {
      return copy.progressLangs.replace("{n}", n).replace("{total}", total);
    }
    return null;
  }
  return raw;
}

function formatEtaDuration(copy: TryCopy, sec: number): string {
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return fillCopy(copy.etaSeconds, { n: Math.max(1, s) });
  if (s < 3600) return fillCopy(copy.etaMinutes, { n: Math.max(1, Math.round(s / 60)) });
  const hours = Math.round((s / 3600) * 10) / 10;
  return fillCopy(copy.etaHours, { n: hours % 1 === 0 ? String(hours) : hours.toFixed(1) });
}

function jobEffectivePercent(j: BatchJobView): number {
  if (isCompletedStatus(j.status) || j.status === "partial") return 100;
  if (j.status === "failed" || j.status === "dead" || j.status === "cancelled") return 100;
  return Math.max(0, Math.min(100, j.progress?.percent ?? 0));
}

type EtaTrack = { pct: number; at: number; displayEta: number | null };

/**
 * Velocity-based ETA. When percent is flat, only count down — never inflate
 * (the old elapsed/percent formula grew ETA while dehardsub sat at 85%).
 */
function trackEtaSec(
  track: Map<string, EtaTrack>,
  key: string,
  pct: number,
  nowSec: number
): number | null {
  const p = Math.max(0, Math.min(100, pct));
  const prev = track.get(key);
  if (!prev) {
    track.set(key, { pct: p, at: nowSec, displayEta: null });
    return null;
  }
  if (p >= 99.5) {
    track.set(key, { pct: p, at: nowSec, displayEta: 0 });
    return 0;
  }
  if (p > prev.pct + 0.4) {
    const dt = nowSec - prev.at;
    const dp = p - prev.pct;
    if (dt >= 1.5 && dp > 0) {
      const raw = (dt / dp) * (100 - p);
      const smoothed =
        prev.displayEta != null && prev.displayEta > 0
          ? prev.displayEta * 0.35 + raw * 0.65
          : raw;
      const eta = Math.max(0, Math.min(12 * 3600, smoothed));
      track.set(key, { pct: p, at: nowSec, displayEta: eta });
      return Math.round(eta);
    }
  }
  // Flat or tiny change: countdown only.
  if (prev.displayEta != null) {
    const left = Math.max(0, prev.displayEta - (nowSec - prev.at));
    track.set(key, { pct: Math.max(prev.pct, p), at: nowSec, displayEta: left });
    return Math.round(left);
  }
  track.set(key, { pct: Math.max(prev.pct, p), at: nowSec, displayEta: null });
  return null;
}

function packTrackedEtaSec(
  track: Map<string, EtaTrack>,
  groupKey: string,
  jobs: BatchJobView[],
  nowSec: number
): number | null {
  const content = jobs.filter((j) => j.lane === "content");
  const media = jobs.filter((j) => j.lane === "media");
  const lanes: Array<{ key: string; jobs: BatchJobView[] }> = [];
  if (content.length) lanes.push({ key: `${groupKey}:content`, jobs: content });
  if (media.length) lanes.push({ key: `${groupKey}:media`, jobs: media });
  if (!lanes.length) lanes.push({ key: groupKey, jobs });
  const etas = lanes
    .map((lane) => {
      const avg =
        lane.jobs.reduce((s, j) => s + jobEffectivePercent(j), 0) / lane.jobs.length;
      return trackEtaSec(track, lane.key, avg, nowSec);
    })
    .filter((n): n is number => n != null);
  return etas.length ? Math.max(...etas) : null;
}

function formatProgressEta(copy: TryCopy, etaSec: number | null | undefined): string | null {
  if (etaSec == null || !Number.isFinite(etaSec) || etaSec < 0) return null;
  if (etaSec === 0) return null;
  return fillCopy(copy.progressEta, { time: formatEtaDuration(copy, etaSec) });
}

/** Owns the 1s ETA clock so the giant TryForm tree does not re-render every second. */
const ProgressEtaSpan = memo(function ProgressEtaSpan({
  trackKey,
  pct,
  copy,
  trackRef,
}: {
  trackKey: string;
  pct: number;
  copy: TryCopy;
  trackRef: MutableRefObject<Map<string, EtaTrack>>;
}) {
  const [label, setLabel] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () => {
      if (!alive) return;
      const eta = trackEtaSec(trackRef.current, trackKey, pct, Date.now() / 1000);
      setLabel(formatProgressEta(copy, eta));
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [trackKey, pct, copy, trackRef]);
  if (!label) return null;
  return <span>{label}</span>;
});

const PackProgressEtaSpan = memo(function PackProgressEtaSpan({
  groupKey,
  jobs,
  copy,
  trackRef,
}: {
  groupKey: string;
  jobs: BatchJobView[];
  copy: TryCopy;
  trackRef: MutableRefObject<Map<string, EtaTrack>>;
}) {
  const [label, setLabel] = useState<string | null>(null);
  const pctKey = jobs.map((j) => `${j.job_id}:${jobEffectivePercent(j)}`).join(",");
  useEffect(() => {
    let alive = true;
    const tick = () => {
      if (!alive) return;
      const eta = packTrackedEtaSec(trackRef.current, groupKey, jobs, Date.now() / 1000);
      setLabel(formatProgressEta(copy, eta));
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
    // pctKey captures progress; jobs identity is intentional for lane membership.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [groupKey, pctKey, copy, trackRef]);
  if (!label) return null;
  return <span>{label}</span>;
});

function jobPollFingerprint(j: {
  status?: string;
  error?: string | null;
  progress?: Progress | null;
  updated_at?: number;
}): string {
  return [
    j.status || "",
    j.error || "",
    j.progress?.percent ?? "",
    j.progress?.stage ?? "",
    j.progress?.detail ?? "",
    j.updated_at ?? "",
  ].join("|");
}

const POLL_MS_VISIBLE = 4000;
const POLL_MS_HIDDEN = 20000;

/** 子进程 stderr 常混入 ANSI 转义序列（进度条/光标控制），直接展示会是乱码。 */
function stripAnsi(s?: string | null): string {
  if (!s) return "";
  return s
    .replace(/\x1b\[[0-9;?]*[a-zA-Z]/g, "")
    .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, "")
    .trim();
}

function parseRanges(rows: ClipRow[], segmentMax: number, max: number) {
  return rows
    .map((c) => ({ start: Number(c.start), end: Number(c.end) }))
    .filter(
      (c) =>
        Number.isFinite(c.start) &&
        Number.isFinite(c.end) &&
        c.end > c.start &&
        c.start >= 0
    )
    .map((c) => ({
      start: Math.min(c.start, max),
      end: Math.min(c.end, max),
    }))
    .map((c) =>
      c.end - c.start > segmentMax ? { start: c.start, end: c.start + segmentMax } : c
    )
    .filter((c) => c.end > c.start);
}

function intentLabel(
  copy: TryCopy,
  intent: TryIntentKind,
  langCount: number,
  postprocOn = false
) {
  switch (intent) {
    case "post":
      return copy.intentPost.replace("{n}", String(langCount));
    case "clips":
      return copy.intentClips;
    case "media":
    case "frames":
      return postprocOn ? copy.intentPostproc : copy.intentMedia;
    case "noop":
      return copy.intentNoop;
    default:
      return copy.intentFull;
  }
}

export function TryForm({ locale, copy }: { locale: Locale; copy: TryCopy }) {
  const [tab, setTab] = useState<"url" | "upload">("url");
  const [urlsText, setUrlsText] = useState("");
  const [sessionid, setSessionid] = useState("");
  const [urlProbe, setUrlProbe] = useState<UrlProbeResult | null>(null);
  const [batchQueued, setBatchQueued] = useState(0);
  const [sourceMedia, setSourceMedia] = useState<Record<string, SourceMediaState>>({});
  const [sourceDurations, setSourceDurations] = useState<Record<string, number>>({});
  const [files, setFiles] = useState<File[]>([]);
  const [fileDragOver, setFileDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [targetLangs, setTargetLangs] = useState<SubtitleLocale[]>(() => [...subtitleLangs]);
  const [wantTranslate, setWantTranslate] = useState(true);
  const [wantNotes, setWantNotes] = useState(true);
  const [wantClips, setWantClips] = useState(false);
  const [wantEnhance, setWantEnhance] = useState(false);
  const [wantDehardsub, setWantDehardsub] = useState(false);
  const [wantDeblur, setWantDeblur] = useState(false);
  const [wantCompress, setWantCompress] = useState(false);
  const [wantConcat, setWantConcat] = useState(false);
  const [wantRemix, setWantRemix] = useState(false);
  const [wantPublish, setWantPublish] = useState(false);
  /** REQ-A03: per-WF input override, e.g. { enhance: "source" } */
  const [inputFromMap, setInputFromMap] = useState<Record<string, string>>({});
  const [kpFillBusy, setKpFillBusy] = useState(false);
  const [publishPlatforms, setPublishPlatforms] = useState<string[]>([]);
  const [enhanceStrength, setEnhanceStrength] = useState<"light" | "medium" | "strong">(
    "medium"
  );
  const [compressHeight, setCompressHeight] = useState(720);
  const [compressCrf, setCompressCrf] = useState(28);
  const [videoDur, setVideoDur] = useState<number | null>(null);
  const [cachedDone, setCachedDone] = useState(false);
  const [prevLangs, setPrevLangs] = useState<string | null>(null);
  const [prevFrameOpts, setPrevFrameOpts] = useState<FrameOptsLike | null>(null);
  const [langsOpen, setLangsOpen] = useState(false);
  const [langsQuery, setLangsQuery] = useState("");
  const [favOnly, setFavOnly] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  // Dehardsub human-confirm gate (detect → modal → confirm → enqueue).
  const [dhConfirm, setDhConfirm] = useState<null | {
    previewSrc: string;
    width: number;
    height: number;
    boxes: DhBox[];
    dynamicWatermarks: DhDynamic[];
    work_dir: string;
    loading: boolean;
    error: string | null;
  }>(null);
  const dhGateRef = useRef({ skip: false, forceNoDehardsub: false });
  const onSubmitRef = useRef<((e: React.FormEvent) => void) | null>(null);
  const [poll, setPoll] = useState<Poll | null>(null);
  const [batchJobs, setBatchJobs] = useState<BatchJobView[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [queuePaused, setQueuePaused] = useState(false);
  const [jobActionBusy, setJobActionBusy] = useState<number | null>(null);
  const [groupActionBusy, setGroupActionBusy] = useState<string | null>(null);
  const [localOpenBusy, setLocalOpenBusy] = useState<string | null>(null);
  const [statusDrawerOpen, setStatusDrawerOpen] = useState(false);
  const [workView, setWorkView] = useState<"new" | "active" | "done">("new");
  const [batchOpen, setBatchOpen] = useState(true);
  const [historyJobs, setHistoryJobs] = useState<HistoryJob[]>([]);
  const [historyRefreshing, setHistoryRefreshing] = useState(false);
  const [expandedJobIds, setExpandedJobIds] = useState<Set<number>>(new Set());
  const [expandedGroupKeys, setExpandedGroupKeys] = useState<Set<string>>(new Set());
  const [jobDetails, setJobDetails] = useState<Record<number, Poll>>({});
  const [detailLoading, setDetailLoading] = useState<Set<number>>(new Set());
  const [jobStepsById, setJobStepsById] = useState<Record<number, JobStep[]>>({});
  const [stepRetryBusy, setStepRetryBusy] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const probeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pollFailRef = useRef(0);
  const langsDdRef = useRef<HTMLDivElement | null>(null);
  const langsSearchRef = useRef<HTMLInputElement | null>(null);
  const batchJobsRef = useRef(batchJobs);
  batchJobsRef.current = batchJobs;
  const historyJobsRef = useRef(historyJobs);
  historyJobsRef.current = historyJobs;

  const parsedUrls = useMemo(() => parseUrlLines(urlsText), [urlsText]);

  const sourceItems = useMemo(() => {
    if (tab === "url") {
      return parsedUrls.map((url) => ({
        key: sourceKeyUrl(url),
        label: url,
      }));
    }
    return files.map((f) => ({
      key: sourceKeyFile(f),
      label: f.name,
    }));
  }, [tab, parsedUrls, files]);

  const sourceKeysSig = sourceItems.map((s) => s.key).join("\n");

  useEffect(() => {
    setStatusDrawerOpen(false);
  }, [workView]);

  useEffect(() => {
    if (!statusDrawerOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setStatusDrawerOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [statusDrawerOpen]);

  useEffect(() => {
    const keys = sourceKeysSig ? sourceKeysSig.split("\n").filter(Boolean) : [];
    setSourceMedia((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const key of keys) {
        if (!next[key]) {
          // New item: copy first existing card if any, else auto defaults.
          const seed = Object.values(prev)[0];
          next[key] = seed
            ? { ...cloneSourceMedia(seed.frames, seed.gifRanges, seed.clips), open: true }
            : defaultSourceMedia("auto");
          changed = true;
        }
      }
      for (const key of Object.keys(next)) {
        if (!keys.includes(key)) {
          delete next[key];
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [sourceKeysSig]);

  const cookiesBlockSubmit = Boolean(urlProbe?.block_submit);
  const cookiesReady = !cookiesBlockSubmit && (parsedUrls.length > 0 || Boolean(urlProbe?.ok));
  const linkRangeError = sourceItems.reduce<string | null>((found, { key }) => {
    if (found) return found;
    const sm = sourceMedia[key];
    if (!sm) return null;
    const dur = sourceDurations[key] ?? videoDur;
    const gErr =
      sm.frames === "none"
        ? null
        : validateClipRows(sm.gifRanges, dur, copy, {
            segmentMax: GIF_SEGMENT_MAX,
            tooLongMsg: copy.gifTooLong,
          });
    if (gErr) return gErr;
    return validateClipRows(sm.clips, dur, copy, {
      segmentMax: CLIP_SEGMENT_MAX,
      tooLongMsg: copy.clipsTooLong,
    });
  }, null);
  const allLangsSelected = targetLangs.length === subtitleLangs.length;

  const batchHasClips = sourceItems.some(({ key }) => {
    const sm = sourceMedia[key];
    return sm?.clips.some((r) => r.start.trim() && r.end.trim());
  });
  const batchHasGif = sourceItems.some(({ key }) => {
    const sm = sourceMedia[key];
    if (!sm || sm.frames === "none") return false;
    if (sm.frames === "gif" || sm.frames === "jpg") return true;
    return sm.gifRanges.some((r) => r.start.trim() && r.end.trim());
  });
  const batchFrames =
    sourceMedia[sourceItems[0]?.key || ""]?.frames ||
    (batchHasGif ? "gif" : batchHasClips ? "none" : "auto");

  const firstSourceKey =
    sourceItems.find(({ key }) => sourceMedia[key]?.open !== undefined)?.key ||
    sourceItems[0]?.key;
  const firstSm = firstSourceKey
    ? sourceMedia[firstSourceKey] || defaultSourceMedia("auto")
    : null;
  const firstDur = firstSourceKey
    ? (sourceDurations[firstSourceKey] ?? videoDur)
    : videoDur;
  const firstMax = clipLimit(firstDur);
  const newFrameOpts: FrameOptsLike | null = firstSm
    ? (() => {
        const clips = parseRanges(firstSm.clips, CLIP_SEGMENT_MAX, firstMax);
        const gifRanges =
          firstSm.frames === "none"
            ? []
            : parseRanges(firstSm.gifRanges, GIF_SEGMENT_MAX, firstMax);
        const gifSec =
          gifRanges.length > 0
            ? Math.min(
                GIF_SEGMENT_MAX,
                Math.max(...gifRanges.map((r) => r.end - r.start), 1)
              )
            : 4;
        return {
          frames: firstSm.frames,
          gif_sec: gifSec,
          clips,
          gif_ranges: gifRanges,
        };
      })()
    : {
        frames: batchFrames,
        gif_sec: 4,
        clips: [],
        gif_ranges: [],
      };

  const filledClipCount = (key: string) =>
    (sourceMedia[key]?.clips || []).filter((r) => r.start.trim() && r.end.trim()).length;
  const concatMissingRanges =
    wantConcat &&
    (sourceItems.length === 0 || sourceItems.some(({ key }) => filledClipCount(key) < 2));
  const hasAnyModule =
    wantTranslate ||
    wantNotes ||
    wantDehardsub ||
    wantDeblur ||
    wantEnhance ||
    wantCompress ||
    wantConcat ||
    wantRemix ||
    wantPublish ||
    (wantClips && (batchHasClips || batchHasGif));
  const stagesPayload = composeTryStages({
    wantTranslate,
    wantNotes,
    hasMedia: wantClips && (batchHasClips || batchHasGif || batchFrames !== "none"),
    wantDehardsub,
    wantDeblur,
    wantEnhance,
    wantCompress,
    wantConcat,
    wantRemix: false, // rail gated — see trans/AI二创设计.md
    wantPublish,
  });
  const plannedIntent: TryIntentKind =
    sourceItems.length > 1 && !cachedDone
      ? "full"
      : resolveTryIntent({
          jobStatus: cachedDone ? urlProbe?.job_status || "done" : null,
          stages: stagesPayload,
          frames: batchFrames,
          hasClips: batchHasClips,
          hasGifRanges: batchHasGif,
          newLangs: targetLangs,
          prevLangs,
          newFrameOpts,
          prevFrameOpts,
        }).intent;
  const plannedIntentText = intentLabel(
    copy,
    plannedIntent,
    targetLangs.length,
    wantDehardsub || wantDeblur || wantEnhance || wantCompress || wantConcat || wantRemix || wantPublish
  );
  const langsSummary = allLangsSelected
    ? copy.langsAllLabel
    : targetLangs.length === 0
      ? copy.langsPick
      : targetLangs
          .slice(0, 3)
          .map((c) => subtitleLangName(c))
          .join(locale.startsWith("zh") ? "、" : ", ") +
        (targetLangs.length > 3 ? ` +${targetLangs.length - 3}` : "");

  useEffect(() => {
    if (!langsOpen) return;
    const root = document.documentElement;
    root.classList.add("langs-sheet-open");
    const onPointer = (e: MouseEvent | TouchEvent) => {
      const el = langsDdRef.current;
      if (!el) return;
      if (e.target instanceof Node && !el.contains(e.target)) setLangsOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLangsOpen(false);
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("touchstart", onPointer, { passive: true });
    document.addEventListener("keydown", onKey);
    return () => {
      root.classList.remove("langs-sheet-open");
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("touchstart", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [langsOpen]);

  function patchSourceMedia(key: string, patch: Partial<SourceMediaState>) {
    setSourceMedia((prev) => ({
      ...prev,
      [key]: { ...(prev[key] || defaultSourceMedia("auto")), ...patch },
    }));
  }

  function syncFirstToAll() {
    const firstKey = sourceItems[0]?.key;
    const first = firstKey ? sourceMedia[firstKey] : null;
    if (!first) return;
    setSourceMedia((prev) => {
      const next = { ...prev };
      for (const { key } of sourceItems) {
        next[key] = {
          ...cloneSourceMedia(first.frames, first.gifRanges, first.clips),
          open: prev[key]?.open ?? true,
        };
      }
      return next;
    });
  }

  function setSourceRangeField(
    key: string,
    which: "gif" | "mp4",
    index: number,
    field: "start" | "end",
    raw: string
  ) {
    const sm = sourceMedia[key] || defaultSourceMedia("auto");
    const dur = sourceDurations[key] ?? videoDur;
    const max = clipLimit(dur);
    const v = sanitizeSecInput(raw, max);
    if (which === "gif") {
      const next = [...(sm.gifRanges.length ? sm.gifRanges : [{ start: "", end: "" }])];
      next[index] = { ...next[index], [field]: v };
      patchSourceMedia(key, { gifRanges: next });
    } else {
      const next = [...(sm.clips.length ? sm.clips : [{ start: "", end: "" }])];
      next[index] = { ...next[index], [field]: v };
      patchSourceMedia(key, { clips: next });
    }
  }

  function addSourceRange(key: string, which: "gif" | "mp4") {
    const sm = sourceMedia[key] || defaultSourceMedia("auto");
    if (which === "gif") {
      patchSourceMedia(key, {
        gifRanges: [
          ...(sm.gifRanges.length ? sm.gifRanges : [{ start: "", end: "" }]),
          { start: "", end: "" },
        ],
      });
    } else {
      patchSourceMedia(key, {
        clips: [...(sm.clips.length ? sm.clips : [{ start: "", end: "" }]), { start: "", end: "" }],
      });
    }
  }

  function removeSourceRange(key: string, which: "gif" | "mp4", index: number) {
    const sm = sourceMedia[key] || defaultSourceMedia("auto");
    if (which === "gif") {
      const base = sm.gifRanges.length ? sm.gifRanges : [{ start: "", end: "" }];
      const next = base.filter((_, j) => j !== index);
      patchSourceMedia(key, { gifRanges: next.length ? next : [{ start: "", end: "" }] });
    } else {
      const base = sm.clips.length ? sm.clips : [{ start: "", end: "" }];
      const next = base.filter((_, j) => j !== index);
      patchSourceMedia(key, { clips: next.length ? next : [{ start: "", end: "" }] });
    }
  }

  function sourceMediaErrors(key: string): { gif: string | null; clip: string | null } {
    const sm = sourceMedia[key];
    if (!sm) return { gif: null, clip: null };
    const dur = sourceDurations[key] ?? videoDur;
    return {
      gif:
        sm.frames === "none"
          ? null
          : validateClipRows(sm.gifRanges, dur, copy, {
              segmentMax: GIF_SEGMENT_MAX,
              tooLongMsg: copy.gifTooLong,
            }),
      clip: validateClipRows(sm.clips, dur, copy, {
        segmentMax: CLIP_SEGMENT_MAX,
        tooLongMsg: copy.clipsTooLong,
      }),
    };
  }

  function buildSourceEntry(key: string, idField: "url" | "filename", idValue: string) {
    const sm = sourceMedia[key] || defaultSourceMedia("auto");
    const dur = sourceDurations[key] ?? videoDur;
    const max = clipLimit(dur);
    const entryClips = parseRanges(sm.clips, CLIP_SEGMENT_MAX, max);
    const entryGif = sm.frames === "none" ? [] : parseRanges(sm.gifRanges, GIF_SEGMENT_MAX, max);
    const gifSec =
      entryGif.length > 0
        ? Math.min(GIF_SEGMENT_MAX, Math.max(...entryGif.map((r) => r.end - r.start), 1))
        : 4;
    return {
      [idField]: idValue,
      override: true,
      frames: sm.frames,
      gif_sec: gifSec,
      gif_ranges: entryGif,
      clips: entryClips,
      ...(dur != null ? { duration_sec: dur } : {}),
    };
  }

  async function ingestFiles(picked: File[]) {
    setFiles(picked);
    const durations: Record<string, number> = {};
    for (const f of picked) {
      const key = sourceKeyFile(f);
      const dur = await readFileDuration(f);
      if (dur != null && dur > 0) durations[key] = dur;
    }
    setSourceDurations((prev) => {
      const next = { ...prev };
      for (const key of Object.keys(next)) {
        if (!key.startsWith("file:")) continue;
        if (!picked.some((f) => sourceKeyFile(f) === key)) delete next[key];
      }
      return { ...next, ...durations };
    });
    if (picked.length === 1) {
      const d = durations[sourceKeyFile(picked[0])];
      applyVideoDuration(d ?? null);
    } else if (!picked.length) {
      applyVideoDuration(null);
    }
  }

  function mergePickedFiles(incoming: FileList | File[]) {
    const list = Array.from(incoming).filter((f) => {
      const name = f.name.toLowerCase();
      return (
        f.type.startsWith("video/") ||
        f.type.startsWith("audio/") ||
        /\.(mp4|mov|mkv|webm|m4a|wav)$/i.test(name)
      );
    });
    if (!list.length) return;
    const byKey = new Map<string, File>();
    for (const f of files) byKey.set(sourceKeyFile(f), f);
    for (const f of list) byKey.set(sourceKeyFile(f), f);
    void ingestFiles([...byKey.values()]);
  }

  function removeFileAt(index: number) {
    const next = files.filter((_, i) => i !== index);
    void ingestFiles(next);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  function clearFiles() {
    void ingestFiles([]);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  function toggleLang(code: SubtitleLocale) {
    setTargetLangs((prev) =>
      prev.includes(code) ? prev.filter((x) => x !== code) : [...prev, code]
    );
  }

  function applyVideoDuration(sec: number | null) {
    if (sec == null || !(sec > 0)) {
      setVideoDur(null);
      return;
    }
    const d = Math.round(sec * 10) / 10;
    setVideoDur(d);
    setSourceMedia((prev) => {
      let changed = false;
      const next: Record<string, SourceMediaState> = {};
      for (const [key, sm] of Object.entries(prev)) {
        const clampRows = (rows: ClipRow[]) =>
          rows.map((row) => ({
            start: sanitizeSecInput(row.start, d),
            end: sanitizeSecInput(row.end, d),
          }));
        const gifRanges = clampRows(sm.gifRanges);
        const clips = clampRows(sm.clips);
        if (
          gifRanges.some((r, i) => r.start !== sm.gifRanges[i]?.start || r.end !== sm.gifRanges[i]?.end) ||
          clips.some((r, i) => r.start !== sm.clips[i]?.start || r.end !== sm.clips[i]?.end)
        ) {
          changed = true;
          next[key] = { ...sm, gifRanges, clips };
        } else {
          next[key] = sm;
        }
      }
      return changed ? next : prev;
    });
  }

  const stopPoll = useCallback(() => {
    if (timer.current) {
      clearTimeout(timer.current);
      clearInterval(timer.current);
      timer.current = null;
    }
  }, []);

  const expandedJobIdsRef = useRef(expandedJobIds);
  expandedJobIdsRef.current = expandedJobIds;

  const schedulePoll = useCallback(() => {
    if (timer.current) {
      clearTimeout(timer.current);
      clearInterval(timer.current);
      timer.current = null;
    }
    const delay =
      typeof document !== "undefined" && document.visibilityState !== "visible"
        ? POLL_MS_HIDDEN
        : POLL_MS_VISIBLE;
    timer.current = setTimeout(() => {
      timer.current = null;
      void refreshJobsRef.current?.();
    }, delay);
  }, []);

  const refreshJobsRef = useRef<(() => Promise<void>) | null>(null);

  const resetForm = useCallback(() => {
    stopPoll();
    if (probeTimer.current) {
      clearTimeout(probeTimer.current);
      probeTimer.current = null;
    }
    pollFailRef.current = 0;
    batchJobsRef.current = [];
    if (fileInputRef.current) fileInputRef.current.value = "";
    setUrlsText("");
    setSessionid("");
    setUrlProbe(null);
    setBatchQueued(0);
    setSourceMedia({});
    setSourceDurations({});
    setFiles([]);
    setFileDragOver(false);
    setVideoDur(null);
    setCachedDone(false);
    setPrevLangs(null);
    setPrevFrameOpts(null);
    setTargetLangs([...subtitleLangs]);
    setWantTranslate(true);
    setWantNotes(true);
    setWantClips(false);
    setWantDehardsub(false);
    setWantDeblur(false);
    setWantEnhance(false);
    setInputFromMap({});
    setWantCompress(false);
    setWantConcat(false);
    setWantRemix(false);
    setWantPublish(false);
    setPublishPlatforms([]);
    setEnhanceStrength("medium");
    setCompressHeight(720);
    setCompressCrf(28);
    setLangsOpen(false);
    setLangsQuery("");
    setSubmitting(false);
    setPoll(null);
    setBatchJobs([]);
    setJobStepsById({});
    setJobDetails({});
    setExpandedJobIds(new Set());
    setDetailLoading(new Set());
    setStepRetryBusy(null);
    setStatusDrawerOpen(false);
    setBatchOpen(true);
    setErr(null);
  }, [stopPoll]);

  const loadJobSteps = useCallback(async (jobIds: number[]) => {
    const uniq = [...new Set(jobIds.filter((n) => Number.isFinite(n) && n > 0))];
    if (!uniq.length) return;
    const next: Record<number, JobStep[]> = {};
    await Promise.all(
      uniq.map(async (id) => {
        try {
          const r = await fetch(`${API}/api/try/${id}/steps`);
          if (!r.ok) return;
          const data = (await r.json()) as { steps?: JobStep[] };
          if (data.steps && data.steps.length) next[id] = data.steps;
        } catch {
          /* ignore */
        }
      })
    );
    if (Object.keys(next).length) {
      setJobStepsById((prev) => ({ ...prev, ...next }));
    }
  }, []);

  /** 拉取单个 job 的整包快照（含 pack_tasks / 步骤摘要），供「当前任务」展开详情用。 */
  const loadJobDetail = useCallback(
    async (jobId: number, background = false) => {
      if (!Number.isFinite(jobId) || jobId <= 0) return;
      if (!background) {
        setDetailLoading((prev) => new Set(prev).add(jobId));
      }
      try {
        const r = await fetch(`${API}/api/try/${jobId}`);
        if (!r.ok) throw new Error(await r.text());
        const data = (await r.json()) as Poll;
        setJobDetails((prev) => ({ ...prev, [jobId]: data }));
        const ids = [
          jobId,
          ...((data.pack_tasks || [])
            .filter(
              (t) =>
                t.workflow === "translate" ||
                t.workflow === "notes" ||
                (t.steps_summary?.total || 0) > 0
            )
            .map((t) => t.job_id) || []),
        ];
        void loadJobSteps(ids);
      } catch {
        /* detail is best-effort; the panel progress still reflects real state */
      } finally {
        if (!background) {
          setDetailLoading((prev) => {
            const next = new Set(prev);
            next.delete(jobId);
            return next;
          });
        }
      }
    },
    [loadJobSteps]
  );

  const toggleJobDetail = useCallback(
    (jobId: number) => {
      if (!Number.isFinite(jobId) || jobId <= 0) return;
      const willOpen = !expandedJobIds.has(jobId);
      setExpandedJobIds((prev) => {
        const next = new Set(prev);
        if (next.has(jobId)) next.delete(jobId);
        else next.add(jobId);
        return next;
      });
      // 副作用移出 state updater：避免 StrictMode 下重复触发拉取。
      if (willOpen && !jobDetails[jobId]) void loadJobDetail(jobId);
    },
    [expandedJobIds, jobDetails, loadJobDetail]
  );

  const toggleGroup = useCallback((key: string) => {
    setExpandedGroupKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);

  const refreshJobs = useCallback(async () => {
    // One batched /active fetch instead of N× /api/try/{id} (was 9 sequential round-trips).
    try {
      const r = await fetch(`${API}/api/try/active`);
      if (!r.ok) throw new Error(await r.text());
      const data = (await r.json()) as {
        jobs?: Poll[];
        paused?: boolean;
      };
      if (data.paused != null) setQueuePaused(Boolean(data.paused));
      const jobs = (data.jobs || []).filter(
        (j) => j.job_id && !isTerminalStatus(j.status)
      ) as Poll[];

      pollFailRef.current = 0;
      setErr((prev) => (prev === copy.apiDown ? null : prev));

      if (!jobs.length) {
        // Mark in-flight rows terminal locally; history poll reconciles shortly.
        setBatchJobs((prev) => {
          const next = prev.map((j) =>
            isTerminalStatus(j.status) ? j : { ...j, status: "done" }
          );
          const changed = next.some((j, i) => j !== prev[i]);
          if (!changed) return prev;
          batchJobsRef.current = next;
          return next;
        });
        stopPoll();
        return;
      }

      const mapped: BatchJobView[] = jobs.map((j) => ({
        job_id: j.job_id,
        label: j.title || String(j.job_id),
        status: j.status,
        path: j.path,
        title: j.title,
        platform: j.platform,
        video_id: j.video_id,
        pack_id: j.pack_id,
        workflow: j.workflow,
        lane: j.lane,
        error: j.error ?? null,
        progress: j.progress,
        created_at: j.created_at,
        updated_at: j.updated_at,
      }));

      setBatchJobs((prev) => {
        const prevById = new Map(prev.map((j) => [j.job_id, j]));
        let changed = prev.length !== mapped.length;
        const next = mapped.map((j) => {
          const old = prevById.get(j.job_id);
          if (old && jobPollFingerprint(old) === jobPollFingerprint(j)) {
            return old;
          }
          changed = true;
          return old ? { ...old, ...j } : j;
        });
        if (!changed) return prev;
        batchJobsRef.current = next;
        return next;
      });

      const processing = jobs.find((j) => j.status === "processing");
      const pending = jobs.find((j) => j.status === "pending");
      const nextPoll = processing || pending || jobs[0];
      if (nextPoll) {
        setPoll((prev) => {
          if (
            prev &&
            prev.job_id === nextPoll.job_id &&
            jobPollFingerprint(prev) === jobPollFingerprint(nextPoll)
          ) {
            return prev;
          }
          return nextPoll;
        });
        if (nextPoll.duration_sec != null && nextPoll.duration_sec > 0) {
          applyVideoDuration(nextPoll.duration_sec);
        }
      }

      // Steps / pack detail only for rows the user expanded — not every poll.
      const openIds = [...expandedJobIdsRef.current];
      for (const id of openIds) {
        const hit = jobs.find((j) => j.job_id === id);
        if (!hit) continue;
        setJobDetails((prev) => {
          const cur = prev[id];
          if (cur && jobPollFingerprint(cur) === jobPollFingerprint(hit)) return prev;
          return { ...prev, [id]: hit };
        });
        if (
          hit.workflow === "translate" ||
          hit.workflow === "notes" ||
          (hit.steps_summary?.total || 0) > 0
        ) {
          void loadJobSteps([id]);
        }
      }

      schedulePoll();
    } catch (e) {
      pollFailRef.current += 1;
      if (pollFailRef.current < 3) {
        schedulePoll();
        return;
      }
      setErr(isFetchNetworkError(e) ? copy.apiDown : e instanceof Error ? e.message : String(e));
      stopPoll();
    }
  }, [stopPoll, schedulePoll, copy.apiDown, loadJobSteps]);

  refreshJobsRef.current = refreshJobs;

  const refreshHistory = useCallback(async (quiet = false) => {
    if (!quiet) setHistoryRefreshing(true);
    try {
      const r = await fetch(`${API}/api/try/history?limit=30`);
      if (!r.ok) throw new Error(await r.text());
      const data = (await r.json()) as { jobs?: HistoryJob[] };
      setHistoryJobs(Array.isArray(data.jobs) ? data.jobs : []);
    } catch {
      // history is best-effort; the live poll surfaces real API errors
    } finally {
      // 静默轮询不应抢先清掉手动刷新正在显示的 loading。
      if (!quiet) setHistoryRefreshing(false);
    }
  }, []);

  useEffect(() => {
    // Adaptive history poll: fast only while something is in flight, slow when
    // idle, and paused when the tab is hidden. A fixed 5s poll ran ~12req/min
    // forever (2MB+ of access logs/day) even with zero active jobs.
    const ACTIVE_MS = 5000;
    const IDLE_MS = 30000;
    let timerId: ReturnType<typeof setTimeout> | null = null;
    let disposed = false;

    const hasActive = () => {
      const inBatch = batchJobsRef.current.some((j) => !isTerminalStatus(j.status));
      // historyJobs is state (not a ref); read the latest via a ref kept below.
      const inHistory = historyJobsRef.current.some((j) => !isTerminalStatus(j.status));
      return inBatch || inHistory;
    };
    const tick = async () => {
      if (disposed) return;
      if (document.visibilityState === "visible") await refreshHistory(true);
      if (disposed) return;
      timerId = setTimeout(() => void tick(), hasActive() ? ACTIVE_MS : IDLE_MS);
    };
    void tick();
    const onVisible = () => {
      if (document.visibilityState === "visible" && !disposed) void refreshHistory(true);
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      disposed = true;
      if (timerId) clearTimeout(timerId);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refreshHistory]);

  const retryJobStep = useCallback(
    async (jobId: number, stepKey: string) => {
      const busyKey = `${jobId}:${stepKey}`;
      setStepRetryBusy(busyKey);
      try {
        const r = await fetch(
          `${API}/api/try/${jobId}/steps/${encodeURIComponent(stepKey)}/retry`,
          { method: "POST" }
        );
        if (!r.ok) {
          const body = (await r.json().catch(() => ({}))) as { detail?: string };
          throw new Error(body.detail || r.statusText);
        }
        const data = (await r.json()) as { steps?: JobStep[]; job_status?: string };
        if (data.steps) {
          setJobStepsById((prev) => ({ ...prev, [jobId]: data.steps || [] }));
        }
        setBatchJobs((prev) =>
          prev.map((j) =>
            j.job_id === jobId
              ? { ...j, status: data.job_status || "processing", error: null }
              : j
          )
        );
        if (!timer.current) {
          schedulePoll();
        }
        void refreshJobs();
        // 展开详情里的 pack_tasks 状态/步骤摘要来自 job snapshot，需同步刷新。
        void loadJobDetail(jobId, true);
        void refreshHistory(true);
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      } finally {
        setStepRetryBusy(null);
      }
    },
    [refreshJobs, loadJobDetail, refreshHistory, schedulePoll]
  );

  const toggleQueuePause = useCallback(async () => {
    const path = queuePaused ? "/api/try/queue/resume" : "/api/try/queue/pause";
    try {
      const r = await fetch(`${API}${path}`, { method: "POST" });
      if (!r.ok) throw new Error(await r.text());
      const data = (await r.json()) as { paused?: boolean };
      setQueuePaused(Boolean(data.paused));
      if (!data.paused) void refreshJobs();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, [queuePaused, refreshJobs]);

  const runJobAction = useCallback(
    async (jobId: number, action: "cancel" | "retry") => {
      setJobActionBusy(jobId);
      try {
        const r = await fetch(`${API}/api/try/${jobId}/${action}`, { method: "POST" });
        if (!r.ok) {
          const body = (await r.json().catch(() => ({}))) as { detail?: string };
          throw new Error(body.detail || r.statusText);
        }
        const data = (await r.json()) as Poll & { cancelled_job_ids?: number[] };
        if (data.paused != null) setQueuePaused(Boolean(data.paused));
        const cancelledSet = new Set<number>(
          (data.cancelled_job_ids || []).map((n) => Number(n)).filter((n) => Number.isFinite(n))
        );
        if (action === "cancel") cancelledSet.add(jobId);
        setBatchJobs((prev) =>
          prev.map((j) => {
            if (!cancelledSet.has(j.job_id) && j.job_id !== jobId) return j;
            const hit = j.job_id === jobId;
            return {
              ...j,
              status: hit ? data.status || j.status : action === "cancel" ? "cancelled" : j.status,
              path: hit ? data.path ?? j.path : j.path,
              title: hit ? data.title ?? j.title : j.title,
              error: hit ? data.error ?? null : j.error,
              progress: hit ? data.progress ?? j.progress : j.progress,
            };
          })
        );
        setPoll((prev) => {
          if (!prev) return prev;
          if (prev.job_id === jobId) return { ...prev, ...data };
          if (action === "cancel" && cancelledSet.has(prev.job_id)) {
            return { ...prev, status: "cancelled" };
          }
          return prev;
        });
        // history-only（CLI/手动）任务不进 batchJobs，乐观更新让列表立即归类；
        // 随后 refreshHistory 会与后端对齐。
        setHistoryJobs((prev) =>
          prev.map((j) => {
            if (j.job_id === jobId) {
              return {
                ...j,
                status: data.status || j.status,
                error: data.error ?? null,
                updated_sec_ago: 0,
              };
            }
            if (action === "cancel" && cancelledSet.has(j.job_id)) {
              return { ...j, status: "cancelled", updated_sec_ago: 0 };
            }
            return j;
          })
        );
        if (action === "retry" && !timer.current) {
          schedulePoll();
        }
        void refreshJobs();
        // CLI/手动任务不进 batchJobs，靠 history 轮询刷新，操作后立即同步。
        void refreshHistory(true);
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      } finally {
        setJobActionBusy(null);
      }
    },
    [refreshJobs, refreshHistory, schedulePoll]
  );

  const openLocal = useCallback(
    async (jobId: number, kind: "file" | "folder" | "primary", rel = "") => {
      const key = `${kind}:${jobId}:${rel}`;
      setLocalOpenBusy(key);
      try {
        const path =
          kind === "primary"
            ? `/api/try/${jobId}/open-primary`
            : kind === "file"
              ? `/api/try/${jobId}/open-file?rel=${encodeURIComponent(rel)}`
              : `/api/try/${jobId}/reveal${rel ? `?rel=${encodeURIComponent(rel)}` : ""}`;
        const r = await fetch(`${API}${path}`, { method: "POST" });
        if (!r.ok) {
          const body = (await r.json().catch(() => ({}))) as { detail?: string };
          throw new Error(body.detail || r.statusText);
        }
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      } finally {
        setLocalOpenBusy(null);
      }
    },
    []
  );

  const runBatchAction = useCallback(
    async (busyKey: string, ids: number[], name: string, action: "delete" | "retry") => {
      if (!ids.length) return;
      if (
        action === "delete" &&
        !window.confirm(fillCopy(copy.jobDeleteConfirm, { n: ids.length, name }))
      ) {
        return;
      }
      setGroupActionBusy(busyKey);
      try {
        const r = await fetch(`${API}/api/try/group/action`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ job_ids: ids, action }),
        });
        if (!r.ok) {
          const body = (await r.json().catch(() => ({}))) as { detail?: string };
          throw new Error(body.detail || r.statusText);
        }
        const data = (await r.json()) as { job_ids?: number[] };
        const changed = new Set((data.job_ids || ids).map(Number));
        if (action === "delete") {
          setHistoryJobs((prev) => prev.filter((j) => !changed.has(j.job_id)));
          setBatchJobs((prev) => prev.filter((j) => !changed.has(j.job_id)));
          setExpandedJobIds((prev) => new Set([...prev].filter((id) => !changed.has(id))));
          setExpandedGroupKeys((prev) => new Set([...prev].filter((k) => k !== busyKey)));
          setPoll((prev) => (prev && changed.has(prev.job_id) ? null : prev));
        } else {
          setHistoryJobs((prev) =>
            prev.map((j) =>
              changed.has(j.job_id)
                ? { ...j, status: "pending", error: null, updated_sec_ago: 0 }
                : j
            )
          );
          setBatchJobs((prev) =>
            prev.map((j) =>
              changed.has(j.job_id) ? { ...j, status: "pending", error: null } : j
            )
          );
          setWorkView("active");
          if (!timer.current) {
            schedulePoll();
          }
          void refreshJobs();
        }
        void refreshHistory(true);
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      } finally {
        setGroupActionBusy(null);
      }
    },
    [copy.jobDeleteConfirm, refreshHistory, refreshJobs, schedulePoll]
  );

  const resumedRef = useRef(false);
  useEffect(() => {
    if (resumedRef.current) return;
    resumedRef.current = true;
    let cancelled = false;
    (async () => {
      try {
        const r = await fetch(`${API}/api/try/active`);
        if (!r.ok || cancelled) return;
        const data = (await r.json()) as {
          jobs?: Array<Poll & { job_id: number; title?: string }>;
          paused?: boolean;
        };
        if (data.paused != null) setQueuePaused(Boolean(data.paused));
        const active = (data.jobs || []).filter(
          (j) => j.status === "pending" || j.status === "processing"
        );
        if (!active.length || cancelled) return;
        const mapped = active.map((j) => ({
          job_id: j.job_id,
          label: j.title || String(j.job_id),
          status: j.status,
          path: j.path,
          title: j.title,
          platform: j.platform,
          video_id: j.video_id,
          pack_id: j.pack_id,
          workflow: j.workflow,
          lane: j.lane,
          error: j.error ?? null,
          progress: j.progress,
          created_at: j.created_at,
          updated_at: j.updated_at,
        }));
        setBatchJobs(mapped);
        batchJobsRef.current = mapped;
        setPoll(active[0]);
        if (!timer.current) {
          schedulePoll();
        }
      } catch {
        /* ignore — probe/submit will surface API errors */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [schedulePoll]);

  useEffect(() => () => stopPoll(), [stopPoll]);

  useEffect(() => {
    if (tab !== "url") return;
    const urls = parseUrlLines(urlsText);
    if (urls.length === 0) {
      if (!files.length) applyVideoDuration(null);
      setUrlProbe(null);
      setCachedDone(false);
      setPrevLangs(null);
      setPrevFrameOpts(null);
      return;
    }
    if (probeTimer.current) clearTimeout(probeTimer.current);
    probeTimer.current = setTimeout(async () => {
      try {
        const r = await fetch(`${API}/api/try/probe`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            urls,
            ...(sessionid.trim() ? { sessionid: sessionid.trim() } : {}),
          }),
        });
        if (!r.ok) throw new Error(`probe ${r.status}`);
        const data = (await r.json()) as UrlProbeResult;
        setUrlProbe(data);
        setErr((prev) => (prev === copy.apiDown ? null : prev));
        const done =
          !!data.cached || data.job_status === "done" || data.job_status === "published";
        setCachedDone(done);
        setPrevLangs(typeof data.langs === "string" ? data.langs : done ? "site" : null);
        setPrevFrameOpts(data.frame_opts || null);
        if (data.duration_sec != null) applyVideoDuration(data.duration_sec);
        else if (!files.length) applyVideoDuration(null);
      } catch (e) {
        if (!files.length) applyVideoDuration(null);
        setUrlProbe(null);
        if (isFetchNetworkError(e) || (e instanceof Error && /probe\s+[45]\d\d/.test(e.message))) {
          setErr(copy.apiDown);
        }
      }
    }, 450);
    return () => {
      if (probeTimer.current) clearTimeout(probeTimer.current);
    };
  }, [tab, urlsText, sessionid, files.length, copy.apiDown]);

  // Keep a latest ref so the confirm modal can resume the real submit.
  onSubmitRef.current = onSubmit;

  async function onDehardsubConfirm(boxes: DhBox[], dynamic: DhDynamic[]) {
    const dh = dhConfirm;
    if (!dh) return;
    setDhConfirm({ ...dh, loading: true, error: null });
    try {
      const r = await fetch(`${API}/api/try/dehardsub/confirm`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          work_dir: dh.work_dir,
          boxes,
          dynamic,
          engine: "sttn",
        }),
      });
      const j = await r.json();
      if (!j.ok) {
        setDhConfirm({ ...dh, loading: false, error: j.detail || j.error || "启动去字幕失败" });
        return;
      }
      setDhConfirm(null);
      // Resume the real submit: skip the gate; pipeline won't re-run dehardsub.
      dhGateRef.current.skip = true;
      dhGateRef.current.forceNoDehardsub = true;
      onSubmitRef.current?.({ preventDefault() {} } as unknown as React.FormEvent);
    } catch (e) {
      setDhConfirm({ ...dh, loading: false, error: String(e) });
    }
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    // Consume one-shot gate flags: a confirm-resumed submit skips the gate and
    // tells the main pipeline not to run dehardsub again (handled separately).
    const resumeSubmit = dhGateRef.current.skip;
    const forceNoDehardsub = dhGateRef.current.forceNoDehardsub;
    dhGateRef.current.skip = false;
    dhGateRef.current.forceNoDehardsub = false;
    setErr(null);
    setPoll(null);
    setBatchJobs([]);

    const clipCheck = linkRangeError;
    if (clipCheck) {
      setErr(clipCheck);
      return;
    }
    if (sourceItems.length === 0) {
      setErr(tab === "url" ? copy.urlHint : copy.filesNeedOne);
      return;
    }
    if (concatMissingRanges) {
      setErr(copy.concatNeedTwo);
      return;
    }
    if (!hasAnyModule) {
      setErr(
        locale.startsWith("zh")
          ? "请至少开启一个模块，或添加 GIF/MP4 片段。"
          : "Enable at least one module, or add GIF/MP4 clips."
      );
      return;
    }
    if ((wantTranslate || wantNotes) && targetLangs.length === 0) {
      setErr(copy.langsNeedOne);
      return;
    }

    // Dehardsub human-confirm gate (single URL): detect regions first, show the
    // preview modal, and only enqueue after the user confirms/adjusts boxes.
    if (!resumeSubmit && tab === "url" && wantDehardsub) {
      const gateUrls = parseUrlLines(urlsText);
      if (gateUrls.length === 1) {
        setSubmitting(true);
        try {
          const r = await fetch(`${API}/api/try/dehardsub/detect`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ url: gateUrls[0] }),
          });
          const j = await r.json();
          if (!j.ok) {
            setErr(j.detail || j.error || "去字幕区域检测失败");
            setSubmitting(false);
            return;
          }
          setDhConfirm({
            previewSrc: j.preview_b64
              ? `data:${j.preview_mime || "image/jpeg"};base64,${j.preview_b64}`
              : "",
            width: Number(j.width) || 0,
            height: Number(j.height) || 0,
            boxes: (j.boxes || []).map((b: DhBox) => ({
              ...b,
              x: +b.x,
              y: +b.y,
              w: +b.w,
              h: +b.h,
              role: b.role || "dialogue",
            })),
            dynamicWatermarks: (j.dynamic_watermarks || []) as DhDynamic[],
            work_dir: j.work_dir,
            loading: false,
            error: null,
          });
          setSubmitting(false);
          return;
        } catch (e) {
          setErr(isFetchNetworkError(e) ? copy.apiDown : String(e));
          setSubmitting(false);
          return;
        }
      }
    }

    setSubmitting(true);
    stopPoll();

    try {
      let res: Response;
      const entriesPayload =
        tab === "url"
          ? parseUrlLines(urlsText).map((url) =>
              buildSourceEntry(sourceKeyUrl(url), "url", url)
            )
          : files.map((f) => buildSourceEntry(sourceKeyFile(f), "filename", f.name));
      if (tab === "url") {
        const urls = parseUrlLines(urlsText);
        if (!urls.length) {
          setSubmitting(false);
          return;
        }
        if (cookiesBlockSubmit && !sessionid.trim()) {
          setErr(urlProbe?.message || copy.cookiesBlockBatch.replace("{platforms}", ""));
          setSubmitting(false);
          return;
        }
        res = await fetch(`${API}/api/try/urls`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            urls,
            entries: entriesPayload,
            topic: DEFAULT_TOPIC,
            frames: "auto",
            gif_sec: 4,
            gif_ranges: [],
            clips: [],
            langs: targetLangs,
            want_translate: wantTranslate,
            want_notes: wantNotes,
            want_clips: wantClips,
            want_dehardsub: wantDehardsub && !forceNoDehardsub,
            want_deblur: wantDeblur,
            want_enhance: wantEnhance,
            want_compress: wantCompress,
            want_concat: wantConcat,
            want_remix: false, // rail gated — see trans/AI二创设计.md
            want_publish: wantPublish,
            media_opts: {
              enhance_strength: enhanceStrength,
              compress_height: compressHeight,
              compress_crf: compressCrf,
              publish_platforms: publishPlatforms,
              ...(Object.keys(inputFromMap).length
                ? { input_from: inputFromMap }
                : {}),
            },
            stages: stagesPayload,
            ...(sessionid.trim() ? { sessionid: sessionid.trim() } : {}),
          }),
        });
      } else {
        if (!files.length) {
          setSubmitting(false);
          return;
        }
        const fd = new FormData();
        for (const f of files) {
          fd.append("files", f);
        }
        fd.append("entries", JSON.stringify(entriesPayload));
        fd.append("topic", DEFAULT_TOPIC);
        fd.append("frames", "auto");
        fd.append("gif_sec", "4");
        fd.append("gif_ranges", "[]");
        fd.append("clips", "[]");
        fd.append("langs", JSON.stringify(targetLangs));
        fd.append("want_translate", wantTranslate ? "true" : "false");
        fd.append("want_notes", wantNotes ? "true" : "false");
        fd.append("want_clips", wantClips ? "true" : "false");
        fd.append("want_dehardsub", wantDehardsub ? "true" : "false");
        fd.append("want_deblur", wantDeblur ? "true" : "false");
        fd.append("want_enhance", wantEnhance ? "true" : "false");
        fd.append("want_compress", wantCompress ? "true" : "false");
        fd.append("want_concat", wantConcat ? "true" : "false");
        fd.append("want_remix", "false"); // rail gated — see trans/AI二创设计.md
        fd.append("want_publish", wantPublish ? "true" : "false");
        fd.append(
          "media_opts",
          JSON.stringify({
            enhance_strength: enhanceStrength,
            compress_height: compressHeight,
            compress_crf: compressCrf,
            publish_platforms: publishPlatforms,
            ...(Object.keys(inputFromMap).length
              ? { input_from: inputFromMap }
              : {}),
          })
        );
        fd.append("stages", stagesPayload);
        res = await fetch(`${API}/api/try/uploads`, { method: "POST", body: fd });
      }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error((body as { detail?: string }).detail || res.statusText);
      }
      const data = (await res.json()) as Poll & {
        job_id: number;
        frame_opts?: Poll["frame_opts"];
        noop?: boolean;
        intent?: { intent?: string; reason?: string };
        langs?: string;
        batch?: boolean;
        queued?: number;
        tasks?: Array<{
          job_id: number;
          workflow: string;
          lane?: string;
          stages?: string;
          enqueue?: string;
        }>;
        jobs?: Array<{
          job_id?: number;
          url?: string;
          filename?: string;
          status?: string;
          path?: string;
          title?: string;
          workflow?: string;
          lane?: string;
          error?: string | null;
          progress?: Progress;
          frame_opts?: FrameOptsLike;
          ok?: boolean;
          tasks?: Array<{
            job_id: number;
            workflow: string;
            lane?: string;
            stages?: string;
            enqueue?: string;
          }>;
        }>;
      };
      if (data.batch && typeof data.queued === "number") {
        setBatchQueued(data.queued);
      } else {
        setBatchQueued(0);
      }
      if (typeof data.langs === "string") setPrevLangs(data.langs);
      if (data.frame_opts) setPrevFrameOpts(data.frame_opts);
      else if (data.jobs?.[0]?.frame_opts) setPrevFrameOpts(data.jobs[0].frame_opts);

      const jobsRaw = Array.isArray(data.jobs) ? data.jobs : [];
      let mapped: Array<{
        job_id: number;
        label: string;
        status: string;
        path?: string;
        title?: string;
        workflow?: string;
        lane?: string;
        error?: string | null;
        progress?: Progress;
      }> = [];
      if (jobsRaw.length > 0) {
        for (const j of jobsRaw) {
          const tasks = Array.isArray(j.tasks) ? j.tasks : [];
          if (tasks.length > 0) {
            for (const t of tasks) {
              if (typeof t.job_id !== "number") continue;
              mapped.push({
                job_id: t.job_id,
                label: `${j.url || j.filename || j.title || ""} · ${t.workflow}`.trim(),
                status: j.status || (j.ok === false ? "failed" : "pending"),
                path: j.path,
                title: j.title,
                workflow: t.workflow,
                lane: t.lane,
                error: j.error ?? null,
                progress: j.progress,
              });
            }
          } else if (typeof j.job_id === "number") {
            mapped.push({
              job_id: j.job_id,
              label: j.url || j.filename || j.title || String(j.job_id),
              status: j.status || (j.ok === false ? "failed" : "pending"),
              path: j.path,
              title: j.title,
              workflow: j.workflow,
              lane: j.lane,
              error: j.error ?? null,
              progress: j.progress,
            });
          }
        }
      } else if (Array.isArray(data.tasks) && data.tasks.length > 0) {
        mapped = data.tasks
          .filter((t) => typeof t.job_id === "number")
          .map((t) => ({
            job_id: t.job_id,
            label: `${sourceItems[0]?.label || ""} · ${t.workflow}`.trim(),
            status: data.status || "pending",
            path: data.path,
            title: data.title,
            workflow: t.workflow,
            lane: t.lane,
            error: data.error ?? null,
            progress: data.progress,
          }));
      } else if (typeof data.job_id === "number") {
        mapped = [
          {
            job_id: data.job_id,
            label: sourceItems[0]?.label || String(data.job_id),
            status: data.status || "pending",
            path: data.path,
            title: data.title,
            workflow: data.workflow,
            lane: data.lane,
            error: data.error ?? null,
            progress: data.progress,
          },
        ];
      }
      setBatchJobs(mapped);
      batchJobsRef.current = mapped;

      if (data.noop) {
        setCachedDone(true);
        setSubmitting(false);
        setPoll({ ...data, status: data.status || "done" });
        return;
      }
      if (data.status === "done" || data.status === "published") {
        setCachedDone(true);
      }
      setPoll(data);
      const allTerminal =
        mapped.length > 0 && mapped.every((j) => isTerminalStatus(j.status));
      const terminal =
        allTerminal ||
        isTerminalStatus(data.status);
      if (terminal || mapped.length === 0) {
        setSubmitting(false);
      } else {
        schedulePoll();
        await refreshJobs();
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setErr(isFetchNetworkError(e) || msg.toLowerCase().includes("fetch") ? copy.apiDown : msg);
      setSubmitting(false);
    }
  }

  const inFlight =
    poll &&
    (poll.status === "pending" || poll.status === "processing");

  const submitLabel = inFlight
    ? poll.status === "processing"
      ? copy.processing
      : copy.submitting
    : copy.submit;

  // history 接口返回全状态；活动与终态必须各归其位，避免终态任务滞留「进行中」。
  const activeHistoryJobs = useMemo(
    () => historyJobs.filter((j) => !isTerminalStatus(j.status)),
    [historyJobs]
  );
  const finishedHistoryJobs = useMemo(
    () => historyJobs.filter((j) => isTerminalStatus(j.status)),
    [historyJobs]
  );

  /** 会话内任务优先（含 path/lane 等更丰富字段），历史里的活动 CLI 任务补进来。只保留未终态。 */
  const currentJobs = useMemo(() => {
    const byId = new Map<number, BatchJobView>();
    for (const j of activeHistoryJobs) {
      byId.set(j.job_id, {
        job_id: j.job_id,
        label: j.title || `${j.platform}:${j.video_id}`,
        title: j.title,
        status: j.status,
        workflow: j.workflow,
        platform: j.platform,
        video_id: j.video_id,
        pack_id: j.pack_id,
        error: j.error,
        progress: j.progress,
        created_at: j.created_at,
        updated_at: j.updated_at,
      });
    }
    for (const j of batchJobs) {
      if (isTerminalStatus(j.status)) continue;
      const prev = byId.get(j.job_id);
      byId.set(j.job_id, {
        ...prev,
        ...j,
        // history 常带 platform/video_id；会话轮询字段更全时也保留来源键。
        platform: j.platform || prev?.platform,
        video_id: j.video_id || prev?.video_id,
        pack_id: j.pack_id ?? prev?.pack_id,
        title: j.title || prev?.title,
        label: j.title || j.label || prev?.label || String(j.job_id),
        created_at: j.created_at ?? prev?.created_at,
        updated_at: j.updated_at ?? prev?.updated_at,
      });
    }
    return sortBatchJobsByWorkflow([...byId.values()]);
  }, [activeHistoryJobs, batchJobs]);

  /** 进行中按来源视频合集；角标与列表都以合集计。 */
  const activeGroups = useMemo(() => {
    const byKey = new Map<string, ActiveJobGroup>();
    for (const j of currentJobs) {
      const key = jobGroupKey(j);
      let group = byKey.get(key);
      if (!group) {
        const asDone: DoneJobView = {
          job_id: j.job_id,
          label: j.label,
          status: j.status,
          title: j.title,
          workflow: j.workflow,
          platform: j.platform,
          video_id: j.video_id,
          pack_id: j.pack_id,
        };
        group = {
          key,
          label: doneJobTitle(asDone, locale),
          source: sourceBadge(asDone, locale),
          jobs: [],
        };
        byKey.set(key, group);
      }
      group.jobs.push(j);
    }
    for (const group of byKey.values()) {
      group.jobs = sortBatchJobsByWorkflow(group.jobs);
    }
    return [...byKey.values()];
  }, [currentJobs, locale]);

  /** 终态任务统一来自 history + 会话内已终态 batchJobs（后者带 path/笔记入口），按 id 去重。 */
  const doneJobs = useMemo(() => {
    const byId = new Map<number, DoneJobView>();
    for (const j of finishedHistoryJobs) {
      byId.set(j.job_id, {
        job_id: j.job_id,
        label: j.title || `${j.platform}:${j.video_id}`,
        status: j.status,
        title: j.title,
        workflow: j.workflow,
        priority: j.priority,
        platform: j.platform,
        video_id: j.video_id,
        pack_id: j.pack_id,
        path: j.path ?? undefined,
        error: j.error,
        updated_sec_ago: j.updated_sec_ago,
        progress: j.progress,
      });
    }
    for (const j of batchJobs) {
      if (!isTerminalStatus(j.status)) continue;
      const prev = byId.get(j.job_id);
      byId.set(j.job_id, {
        job_id: j.job_id,
        label: j.title || j.label,
        status: j.status,
        title: j.title ?? prev?.title,
        workflow: j.workflow ?? prev?.workflow,
        priority: prev?.priority,
        platform: j.platform || prev?.platform,
        video_id: j.video_id || prev?.video_id,
        pack_id: j.pack_id ?? prev?.pack_id,
        path: j.path,
        error: j.error ?? prev?.error,
        updated_sec_ago: prev?.updated_sec_ago,
        progress: j.progress ?? prev?.progress,
      });
    }
    // 保留 history 的「新→旧」顺序；会话内刚终态但还没进 history 的排在前面。
    const inHistory = new Set(finishedHistoryJobs.map((j) => j.job_id));
    const pending = [...byId.values()].filter((j) => !inHistory.has(j.job_id));
    const seen = [...byId.values()].filter((j) => inHistory.has(j.job_id));
    return [...pending, ...seen];
  }, [finishedHistoryJobs, batchJobs]);

  /** 同一来源视频的任务聚成合集；无 video_id 的手动任务按标题聚合。保持 doneJobs 的新→旧顺序。 */
  const doneGroups = useMemo(() => {
    const byKey = new Map<string, DoneJobGroup>();
    for (const j of doneJobs) {
      const key = jobGroupKey(j);
      let group = byKey.get(key);
      if (!group) {
        group = {
          key,
          label: doneJobTitle(j, locale),
          source: sourceBadge(j, locale),
          jobs: [],
        };
        byKey.set(key, group);
      }
      group.jobs.push(j);
    }
    return [...byKey.values()];
  }, [doneJobs, locale]);

  // Expanded pack detail: slower than the active poll, paused while the tab is hidden.
  const openActiveKey = [...expandedJobIds]
    .filter((id) => currentJobs.some((j) => j.job_id === id && !isTerminalStatus(j.status)))
    .sort((a, b) => a - b)
    .join(",");
  useEffect(() => {
    if (!openActiveKey) return;
    const ids = openActiveKey.split(",").map(Number);
    let timerId: ReturnType<typeof setTimeout> | null = null;
    let disposed = false;
    const DETAIL_MS_VISIBLE = 8000;
    const DETAIL_MS_HIDDEN = 20000;
    const schedule = () => {
      if (disposed) return;
      const delay =
        typeof document !== "undefined" && document.visibilityState !== "visible"
          ? DETAIL_MS_HIDDEN
          : DETAIL_MS_VISIBLE;
      timerId = setTimeout(() => {
        timerId = null;
        if (disposed) return;
        if (document.visibilityState === "visible") {
          for (const id of ids) void loadJobDetail(id, true);
        }
        schedule();
      }, delay);
    };
    schedule();
    const onVis = () => {
      if (document.visibilityState !== "visible" || disposed) return;
      for (const id of ids) void loadJobDetail(id, true);
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      disposed = true;
      if (timerId) clearTimeout(timerId);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [openActiveKey, loadJobDetail]);

  const batchCounts = useMemo(() => {
    const total = activeGroups.length;
    const running = activeGroups.filter((g) =>
      g.jobs.some((j) => j.status === "processing")
    ).length;
    const queued = activeGroups.filter(
      (g) =>
        !g.jobs.some((j) => j.status === "processing") &&
        g.jobs.some((j) => j.status === "pending")
    ).length;
    return { total, running, queued };
  }, [activeGroups]);

  const hasActiveBatch = activeGroups.length > 0;

  const etaTrackRef = useRef<Map<string, EtaTrack>>(new Map());
  useEffect(() => {
    const alive = new Set<string>();
    for (const g of activeGroups) {
      alive.add(g.key);
      alive.add(`${g.key}:content`);
      alive.add(`${g.key}:media`);
      for (const j of g.jobs) alive.add(`job:${j.job_id}`);
    }
    for (const key of [...etaTrackRef.current.keys()]) {
      if (!alive.has(key)) etaTrackRef.current.delete(key);
    }
  }, [activeGroups]);

  // Pause / resume the single poll loop with tab visibility (best practice).
  useEffect(() => {
    const onVis = () => {
      if (!batchJobsRef.current.some((j) => !isTerminalStatus(j.status))) return;
      if (document.visibilityState === "visible") void refreshJobsRef.current?.();
      else schedulePoll();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, [schedulePoll]);

  async function fillClipsFromKeyPoints() {
    const jid = poll?.job_id || batchJobs.find((j) => j.job_id)?.job_id;
    if (!jid || !sourceItems.length) {
      setErr(copy.kpFillNeedJob);
      return;
    }
    setKpFillBusy(true);
    setErr(null);
    try {
      const r = await fetch(`${API}/api/try/${jid}/keypoint-clips`);
      const data = (await r.json()) as {
        ok?: boolean;
        detail?: string;
        error?: string;
        clips?: Array<{ start: number; end: number; title?: string }>;
      };
      if (!r.ok || !data.ok) {
        throw new Error(data.detail || data.error || copy.kpFillFailed);
      }
      const rows: ClipRow[] = (data.clips || []).map((c) => ({
        start: String(c.start),
        end: String(c.end),
      }));
      if (!rows.length) {
        throw new Error(copy.kpFillEmpty);
      }
      for (const { key } of sourceItems) {
        patchSourceMedia(key, {
          clips: rows,
          frames: "none",
        });
      }
      setWantClips(true);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setKpFillBusy(false);
    }
  }

  const langsFiltered = useMemo(() => {
    const q = langsQuery.trim().toLowerCase();
    if (!q) return [...subtitleLangs];
    return subtitleLangs.filter((code) => {
      const name = subtitleLangName(code).toLowerCase();
      return name.includes(q) || code.toLowerCase().includes(q);
    });
  }, [langsQuery]);

  useEffect(() => {
    if (!langsOpen) {
      setLangsQuery("");
      return;
    }
    const t = window.setTimeout(() => langsSearchRef.current?.focus(), 30);
    return () => window.clearTimeout(t);
  }, [langsOpen]);

  const renderPackTasks = (tasks: NonNullable<Poll["pack_tasks"]>) =>
    tasks && tasks.length > 0 ? (
      <ul className="try-pack-tasks" aria-label="workflows">
        {tasks.map((t) => {
          const pct =
            t.progress?.percent ??
            (t.status === "done" || t.status === "partial" ? 100 : 0);
          const steps = jobStepsById[t.job_id] || [];
          const langSteps = steps.filter(
            (s) => s.kind === "translate" || s.kind === "notes_localize"
          );
          const summaryLabel =
            t.steps_summary && t.steps_summary.total > 0
              ? fillCopy(copy.stepsSummary, {
                  done: t.steps_summary.done,
                  total: t.steps_summary.total,
                })
              : null;
          return (
            <li key={t.job_id} className={`try-pack-task is-${t.status}`}>
              <div className="try-pack-task-head">
                <span className="try-pack-task-wf">{t.workflow}</span>
                <span className="try-pack-task-st">
                  {jobStatusLabel(copy, t.status)}
                </span>
                {summaryLabel ? (
                  <span className="try-pack-task-steps">{summaryLabel}</span>
                ) : null}
                {t.input_from ? (
                  <span className="try-pack-task-in">←{t.input_from}</span>
                ) : null}
                {t.download_url ? (
                  <a className="try-pack-task-dl" href={t.download_url} download>
                    ↓
                  </a>
                ) : null}
              </div>
              <div
                className="try-progress-bar try-pack-task-bar"
                role="progressbar"
                aria-valuenow={pct}
                aria-valuemin={0}
                aria-valuemax={100}
              >
                <span className="try-progress-fill" style={{ width: `${pct}%` }} />
              </div>
              {langSteps.length > 0 ? (
                <div className="try-step-chips" aria-label={copy.stepLangChips}>
                  {langSteps.map((s) => {
                    const mark = stepChipMark(s);
                    const canRetry =
                      s.status === "failed" ||
                      s.status === "queued" ||
                      s.qa_status === "needs_review";
                    const busy = stepRetryBusy === `${t.job_id}:${s.step_key}`;
                    const label = s.lang || s.step_key.split(".").pop() || s.step_key;
                    return (
                      <button
                        key={s.step_key}
                        type="button"
                        className={`try-step-chip ${stepChipClass(s)}`}
                        title={
                          s.error ||
                          (canRetry ? copy.stepRetry : s.step_key)
                        }
                        disabled={!canRetry || busy || t.status === "processing"}
                        onClick={() => void retryJobStep(t.job_id, s.step_key)}
                      >
                        {label} {mark}
                      </button>
                    );
                  })}
                </div>
              ) : null}
              {t.products && t.products.length > 0 ? (
                <ul className="try-pack-task-products">
                  {t.products.slice(0, 6).map((p) => (
                    <li key={p.rel}>
                      {p.url ? (
                        <a href={p.url.startsWith("/") && !p.url.startsWith("/derived") ? `${API}${p.url}` : p.url} download={p.name}>
                          {p.name}
                        </a>
                      ) : (
                        <span>{p.name}</span>
                      )}
                    </li>
                  ))}
                  {t.products.length > 6 ? (
                    <li>+{t.products.length - 6}</li>
                  ) : null}
                </ul>
              ) : null}
            </li>
          );
        })}
      </ul>
    ) : null;

  const packTasksList = renderPackTasks(poll?.pack_tasks || []);

  const firstProductRel = (jobId: number): string | null => {
    for (const t of jobDetails[jobId]?.pack_tasks || []) {
      const rel = t.products?.[0]?.rel;
      if (rel) return rel;
    }
    return null;
  };

  const localOpenButtons = (jobId: number | undefined, btnClass: string, rel?: string | null) => {
    if (!jobId) return null;
    return (
      <>
        <button
          type="button"
          className={`watch-btn secondary ${btnClass}`}
          disabled={localOpenBusy !== null}
          title={rel || undefined}
          onClick={() => void openLocal(jobId, rel ? "file" : "primary", rel || "")}
        >
          {copy.openFile}
        </button>
        <button
          type="button"
          className={`watch-btn secondary ${btnClass}`}
          disabled={localOpenBusy !== null}
          onClick={() => void openLocal(jobId, "folder", rel || "")}
        >
          {copy.openFolder}
        </button>
      </>
    );
  };

  return (
    <div className="try-panel">
      <div className="try-view-tabs" role="tablist" aria-label={copy.viewTabsLabel}>
        <button
          type="button"
          role="tab"
          id="try-tab-new"
          aria-controls="try-panel-new"
          className={workView === "new" ? "try-view-tab active" : "try-view-tab"}
          aria-selected={workView === "new"}
          onClick={() => setWorkView("new")}
        >
          {copy.viewNew}
        </button>
        <button
          type="button"
          role="tab"
          id="try-tab-active"
          aria-controls="try-panel-active"
          className={workView === "active" ? "try-view-tab active" : "try-view-tab"}
          aria-selected={workView === "active"}
          onClick={() => setWorkView("active")}
        >
          {copy.viewActive}
          {activeGroups.length ? (
            <span className="try-batch-jobs-count">{activeGroups.length}</span>
          ) : null}
          {hasActiveBatch ? <span className="try-view-dot" aria-hidden="true" /> : null}
        </button>
        <button
          type="button"
          role="tab"
          id="try-tab-done"
          aria-controls="try-panel-done"
          className={workView === "done" ? "try-view-tab active" : "try-view-tab"}
          aria-selected={workView === "done"}
          onClick={() => setWorkView("done")}
        >
          {copy.viewDone}
          {doneGroups.length ? (
            <span className="try-batch-jobs-count">{doneGroups.length}</span>
          ) : null}
        </button>
      </div>

      {workView === "new" ? (
        <div id="try-panel-new" role="tabpanel" aria-labelledby="try-tab-new">
      <div className="try-workflow-rail-wrap">
      <div className="try-workflow-lanes" aria-label={copy.modulesSection}>
        <ol className="try-workflow-rail try-workflow-rail-content" aria-label={copy.workflowRailContentLane}>
          <li className="try-workflow-rail-lane-tag" aria-hidden="true">
            <span className="try-workflow-rail-label">{copy.workflowRailContentLane}</span>
          </li>
          <li
            className={sourceItems.length ? "is-done" : "is-active"}
            aria-current={!sourceItems.length ? "step" : undefined}
          >
            <span className="try-workflow-rail-n" aria-hidden="true">
              1
            </span>
            <span className="try-workflow-rail-label">{copy.workflowRailSource}</span>
          </li>
          {(
            [
              {
                id: "translate",
                on: wantTranslate,
                toggle: () => setWantTranslate((v) => !v),
                label: copy.workflowRailTranslate,
              },
              {
                id: "notes",
                on: wantNotes,
                toggle: () => setWantNotes((v) => !v),
                label: copy.workflowRailNotes,
              },
            ] as const
          ).map((wf) => (
            <li key={wf.id} className={wf.on ? "is-on" : "is-off"}>
              <button
                type="button"
                className="try-workflow-rail-toggle"
                aria-pressed={wf.on}
                disabled={submitting}
                onClick={wf.toggle}
              >
                <span className="try-workflow-rail-n" aria-hidden="true">
                  {wf.on ? "✓" : "–"}
                </span>
                <span className="try-workflow-rail-label">{wf.label}</span>
              </button>
            </li>
          ))}
        </ol>
        <ol className="try-workflow-rail try-workflow-rail-media" aria-label={copy.workflowRailMediaLane}>
          <li className="try-workflow-rail-lane-tag" aria-hidden="true">
            <span className="try-workflow-rail-label">{copy.workflowRailMediaLane}</span>
          </li>
          {(
            [
              {
                id: "dehardsub",
                on: wantDehardsub,
                toggle: () => setWantDehardsub((v) => !v),
                label: copy.workflowRailDehardsub,
              },
              {
                id: "clips",
                on: wantClips,
                toggle: () => setWantClips((v) => !v),
                label: copy.workflowRailClips,
              },
              {
                id: "concat",
                on: wantConcat,
                toggle: () => setWantConcat((v) => !v),
                label: copy.workflowRailConcat,
              },
              {
                id: "deblur",
                on: wantDeblur,
                toggle: () => setWantDeblur((v) => !v),
                label: copy.workflowRailDeblur,
              },
              {
                id: "enhance",
                on: wantEnhance,
                toggle: () => setWantEnhance((v) => !v),
                label: copy.workflowRailEnhance,
              },
              {
                id: "compress",
                on: wantCompress,
                toggle: () => setWantCompress((v) => !v),
                label: copy.workflowRailCompress,
              },
            ] as const
          ).map((wf) => (
            <li key={wf.id} className={wf.on ? "is-on" : "is-off"}>
              <button
                type="button"
                className="try-workflow-rail-toggle"
                aria-pressed={wf.on}
                disabled={submitting}
                onClick={wf.toggle}
              >
                <span className="try-workflow-rail-n" aria-hidden="true">
                  {wf.on ? "✓" : "–"}
                </span>
                <span className="try-workflow-rail-label">{wf.label}</span>
              </button>
            </li>
          ))}
        </ol>
      </div>
      <p className="try-workflow-rail-hint">{copy.workflowRailHint}</p>
      </div>
      <div className="try-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          className={tab === "url" ? "try-tab active" : "try-tab"}
          aria-selected={tab === "url"}
          onClick={() => setTab("url")}
        >
          {copy.tabUrl}
        </button>
        <button
          type="button"
          role="tab"
          className={tab === "upload" ? "try-tab active" : "try-tab"}
          aria-selected={tab === "upload"}
          onClick={() => setTab("upload")}
        >
          {copy.tabUpload}
        </button>
      </div>

      <form className="try-form" onSubmit={onSubmit}>
        <section className="try-section try-source">
          <header className="try-section-head">
            <h2 className="try-section-title">{copy.sourceSection}</h2>
          </header>

          {tab === "url" ? (
            <div className="try-source-grid">
              <label className="try-field try-field-url">
                <span>{copy.urlLabel}</span>
                <textarea
                  name="urls"
                  rows={4}
                  value={urlsText}
                  onChange={(e) => setUrlsText(e.target.value)}
                  placeholder={copy.urlPlaceholder}
                  disabled={submitting}
                  required
                  spellCheck={false}
                />
                <p className="try-hint">{copy.urlHint}</p>
                {parsedUrls.length > 0 ? (
                  <p className="try-url-summary" role="status">
                    {fillCopy(copy.urlsParsed, { n: parsedUrls.length })}
                    {(urlProbe?.invalid_count ?? 0) > 0
                      ? ` · ${fillCopy(copy.urlsInvalid, { n: urlProbe?.invalid_count ?? 0 })}`
                      : null}
                  </p>
                ) : null}
              </label>
              <div className="try-cookies">
                {urlProbe?.platforms && Object.keys(urlProbe.platforms).length > 0 ? (
                  <div className="try-cookie-platforms" role="status">
                    <p className="try-cookie-platforms-title">{copy.cookiesPlatformTitle}</p>
                    <ul className="try-cookie-platform-list">
                      {Object.entries(urlProbe.platforms).map(([key, p]) => {
                        const label = platformDisplay(p.label || key, locale);
                        const line =
                          p.required && !p.ok
                            ? copy.cookiesPlatformRequired
                            : p.required && p.ok
                              ? copy.cookiesPlatformReady
                              : p.soft
                                ? copy.cookiesPlatformSoft
                                : copy.cookiesPlatformOptional;
                        const tone =
                          p.required && !p.ok
                            ? "is-error"
                            : p.ok
                              ? "is-ok"
                              : "is-neutral";
                        return (
                          <li key={key} className={`try-cookie-platform ${tone}`}>
                            {fillCopy(line, { platform: label, n: p.count })}
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                ) : null}
                {cookiesBlockSubmit ? (
                  <p className="try-error" role="alert">
                    {urlProbe?.message ||
                      fillCopy(copy.cookiesBlockBatch, {
                        platforms: Object.values(urlProbe?.platforms || {})
                          .filter((p) => p.required && !p.ok)
                          .map((p) => platformDisplay(p.label, locale))
                          .join(locale.startsWith("zh") ? "、" : ", "),
                      })}
                  </p>
                ) : cookiesReady && parsedUrls.some((u) => urlNeedsCookies(u)) ? (
                  <p className="try-hint" role="status">
                    {copy.cookiesOk}
                  </p>
                ) : null}
                {urlProbe?.cookies_local && !sessionid.trim() ? (
                  <p className="try-hint">{copy.cookiesLocalDetected}</p>
                ) : null}
                <label className="try-field">
                  <span>{copy.sessionidLabel}</span>
                  <textarea
                    name="sessionid"
                    rows={3}
                    autoComplete="off"
                    spellCheck={false}
                    value={sessionid}
                    onChange={(e) => setSessionid(e.target.value)}
                    placeholder={copy.sessionidPlaceholder}
                    disabled={submitting}
                    required={cookiesBlockSubmit}
                  />
                </label>
                <p className="try-hint">{copy.cookiesHint}</p>
              </div>
            </div>
          ) : (
            <div className="try-field try-upload-field">
              <span className="try-upload-label">{copy.fileLabel}</span>
              <input
                ref={fileInputRef}
                className="try-dropzone-input"
                type="file"
                accept="video/*,audio/*,.mp4,.mov,.mkv,.webm,.m4a,.wav"
                multiple
                disabled={submitting}
                required={files.length === 0}
                tabIndex={-1}
                aria-hidden="true"
                onChange={(e) => {
                  mergePickedFiles(e.target.files ?? []);
                  // Allow picking the same file again later.
                  e.target.value = "";
                }}
              />
              <button
                type="button"
                className={
                  fileDragOver
                    ? "try-dropzone is-drag"
                    : files.length
                      ? "try-dropzone has-files"
                      : "try-dropzone"
                }
                disabled={submitting}
                aria-label={copy.fileLabel}
                onClick={() => {
                  if (submitting) return;
                  fileInputRef.current?.click();
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    if (!submitting) fileInputRef.current?.click();
                  }
                }}
                onDragEnter={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  if (!submitting) setFileDragOver(true);
                }}
                onDragOver={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  if (!submitting) setFileDragOver(true);
                }}
                onDragLeave={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  const next = e.relatedTarget as Node | null;
                  if (next && e.currentTarget.contains(next)) return;
                  setFileDragOver(false);
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setFileDragOver(false);
                  if (submitting) return;
                  mergePickedFiles(e.dataTransfer.files);
                }}
              >
                <span className="try-dropzone-face">
                  <span className="try-dropzone-icon" aria-hidden="true">
                    <svg viewBox="0 0 48 48" width="40" height="40" fill="none">
                      <rect
                        x="8"
                        y="12"
                        width="32"
                        height="24"
                        rx="4"
                        stroke="currentColor"
                        strokeWidth="2"
                      />
                      <path
                        d="M16 28l6-7 5 5 3-3 6 7"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                      <circle cx="19" cy="20" r="2.2" fill="currentColor" />
                      <path
                        d="M24 6v10M20 10l4-4 4 4"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  </span>
                  <span className="try-dropzone-title">{copy.filesDropTitle}</span>
                  <span className="try-dropzone-browse">{copy.filesDropBrowse}</span>
                  <span className="try-dropzone-types">{copy.filesDropTypes}</span>
                </span>
              </button>
              {files.length > 0 ? (
                <ul className="try-file-list" aria-label={copy.fileLabel}>
                  {files.map((f, i) => (
                    <li key={sourceKeyFile(f)} className="try-file-chip">
                      <span className="try-file-chip-icon" aria-hidden="true">
                        ▶
                      </span>
                      <span className="try-file-chip-meta">
                        <span className="try-file-chip-name" title={f.name}>
                          {f.name}
                        </span>
                        <span className="try-file-chip-size">{formatFileSize(f.size)}</span>
                      </span>
                      <button
                        type="button"
                        className="try-file-chip-remove"
                        disabled={submitting}
                        onClick={() => removeFileAt(i)}
                        aria-label={copy.clipsRemove}
                      >
                        ×
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
              <div className="try-upload-meta">
                <p className="try-hint">{copy.filesHint}</p>
                {files.length > 0 ? (
                  <div className="try-upload-meta-actions">
                    <p className="try-url-summary" role="status">
                      {fillCopy(copy.filesParsed, { n: files.length })}
                    </p>
                    <button
                      type="button"
                      className="try-file-clear"
                      disabled={submitting}
                      onClick={clearFiles}
                    >
                      {copy.filesClear}
                    </button>
                  </div>
                ) : null}
              </div>
            </div>
          )}
        </section>

        {wantClips || wantConcat ? (
          <section className="try-section try-outputs">
            <header className="try-section-head">
              <h2 className="try-section-title">{copy.clipsSection}</h2>
              <div className="try-section-head-actions">
                <button
                  type="button"
                  className="try-sync-first"
                  disabled={submitting || kpFillBusy || !poll?.job_id}
                  onClick={() => void fillClipsFromKeyPoints()}
                >
                  {kpFillBusy ? copy.kpFillBusy : copy.kpFillFromNotes}
                </button>
              {sourceItems.length > 1 ? (
                <button
                  type="button"
                  className="try-sync-first"
                  disabled={submitting}
                  onClick={syncFirstToAll}
                >
                  {copy.applyDefaultsAll}
                </button>
              ) : null}
              </div>
            </header>

            {sourceItems.length === 0 ? (
              <div className="try-workflow-empty" role="status">
                <p className="try-hint">{copy.workflowMediaEmpty}</p>
              </div>
            ) : (
              <div className="try-link-media">
                {sourceItems.length > 1 ? (
                  <p className="try-media-sub">
                    {copy.workflowMediaHint}
                    <span className="try-link-media-count">{sourceItems.length}</span>
                  </p>
                ) : null}
                {sourceItems.map(({ key, label }) => {
                  const sm = sourceMedia[key] || defaultSourceMedia("auto");
                  const dur = sourceDurations[key] ?? videoDur;
                  const itemMax = clipLimit(dur);
                  const errs = sourceMediaErrors(key);
                  return (
                    <TrySourceMediaCard
                      key={key}
                      sourceKey={key}
                      label={label}
                      copy={copy}
                      media={sm}
                      clipMax={itemMax}
                      loading={submitting}
                      gifError={errs.gif}
                      clipError={errs.clip}
                      onToggle={() => patchSourceMedia(key, { open: !sm.open })}
                      onFrames={(value) => patchSourceMedia(key, { frames: value })}
                      onRange={(which, index, field, raw) =>
                        setSourceRangeField(key, which, index, field, raw)
                      }
                      onAddRange={(which) => addSourceRange(key, which)}
                      onRemoveRange={(which, index) =>
                        removeSourceRange(key, which, index)
                      }
                    />
                  );
                })}
              </div>
            )}
          </section>
        ) : null}

        {wantEnhance || wantCompress || wantConcat || wantRemix || wantPublish || wantDeblur || wantDehardsub || wantClips ? (
          <section className="try-section try-postproc">
            <header className="try-section-head">
              <h2 className="try-section-title">
                {[
                  wantDehardsub ? copy.workflowRailDehardsub : null,
                  wantClips ? copy.workflowRailClips : null,
                  wantConcat ? copy.workflowRailConcat : null,
                  wantDeblur ? copy.workflowRailDeblur : null,
                  wantEnhance ? copy.enhanceSection : null,
                  wantCompress ? copy.compressSection : null,
                  wantRemix ? copy.workflowRailRemix : null,
                  wantPublish ? copy.workflowRailPublish : null,
                ]
                  .filter(Boolean)
                  .join(" · ") || copy.modulesSection}
              </h2>
            </header>
            {(wantEnhance || wantCompress || wantDeblur || wantClips || wantConcat || wantRemix) ? (
              <div className="try-field">
                <span>{copy.inputFromLabel}</span>
                {(
                  [
                    ...(wantClips ? (["clips"] as const) : []),
                    ...(wantConcat ? (["concat"] as const) : []),
                    ...(wantDeblur ? (["deblur"] as const) : []),
                    ...(wantEnhance ? (["enhance"] as const) : []),
                    ...(wantCompress ? (["compress"] as const) : []),
                    ...(wantRemix ? (["remix"] as const) : []),
                  ] as Array<
                    "clips" | "concat" | "deblur" | "enhance" | "compress" | "remix"
                  >
                ).map((wf) => (
                    <label key={wf} className="try-select-row">
                      <span>{wf}</span>
                      <select
                        value={inputFromMap[wf] || ""}
                        disabled={submitting}
                        onChange={(e) => {
                          const v = e.target.value;
                          setInputFromMap((prev) => {
                            const next = { ...prev };
                            if (!v) delete next[wf];
                            else next[wf] = v;
                            return next;
                          });
                        }}
                      >
                        <option value="">{copy.inputFromAuto}</option>
                        <option value="source">{copy.inputFromSource}</option>
                        <option value="dehardsub">{copy.workflowRailDehardsub}</option>
                        <option value="concat">{copy.workflowRailConcat}</option>
                        <option value="deblur">{copy.workflowRailDeblur}</option>
                        <option value="enhance">{copy.workflowRailEnhance}</option>
                        <option value="compress">{copy.workflowRailCompress}</option>
                        <option value="remix">{copy.workflowRailRemix}</option>
                      </select>
                    </label>
                  ))}
              </div>
            ) : null}
            {wantConcat ? <p className="try-hint">{copy.concatHint}</p> : null}
            {wantConcat && concatMissingRanges ? (
              <p className="try-error">{copy.concatNeedTwo}</p>
            ) : null}
            {wantEnhance ? (
              <div className="try-field">
                <span>{copy.enhanceStrength}</span>
                <p className="try-hint">{copy.enhanceHint}</p>
                <div className="try-frames-options try-postproc-options">
                  {(
                    [
                      ["light", copy.enhanceLight],
                      ["medium", copy.enhanceMedium],
                      ["strong", copy.enhanceStrong],
                    ] as const
                  ).map(([id, label]) => (
                    <label key={id} className={enhanceStrength === id ? "is-on" : undefined}>
                      <input
                        type="radio"
                        name="enhance-strength"
                        checked={enhanceStrength === id}
                        disabled={submitting}
                        onChange={() => setEnhanceStrength(id)}
                      />
                      <span>{label}</span>
                    </label>
                  ))}
                </div>
              </div>
            ) : null}
            {wantCompress ? (
              <div className="try-field">
                <span>{copy.compressSection}</span>
                <p className="try-hint">{copy.compressHint}</p>
                <label className="try-select-row">
                  <span>{copy.compressHeight}</span>
                  <select
                    value={compressHeight}
                    disabled={submitting}
                    onChange={(e) => setCompressHeight(Number(e.target.value))}
                  >
                    <option value={0}>{copy.compressKeep}</option>
                    <option value={720}>720p</option>
                    <option value={1080}>1080p</option>
                  </select>
                </label>
                <label className="try-select-row">
                  <span>{copy.compressCrf}</span>
                  <input
                    type="number"
                    min={18}
                    max={32}
                    step={1}
                    value={compressCrf}
                    disabled={submitting}
                    onChange={(e) => setCompressCrf(Number(e.target.value) || 28)}
                  />
                </label>
              </div>
            ) : null}
            {wantRemix ? (
              <div className="try-field">
                <span>{copy.remixSection}</span>
                <p className="try-hint">{copy.remixHint}</p>
              </div>
            ) : null}
          </section>
        ) : null}

        {(wantTranslate || wantNotes) ? (
          <section className="try-section try-langs">
            <header className="try-section-head">
              <h2 className="try-section-title">{copy.langsSection}</h2>
            </header>
            <p className="try-media-sub">{copy.langsHint}</p>
            <div className="try-langs-dd" ref={langsDdRef}>
              <button
                type="button"
                className={langsOpen ? "try-langs-trigger is-open" : "try-langs-trigger"}
                aria-expanded={langsOpen}
                aria-haspopup="listbox"
                disabled={submitting}
                onClick={() => setLangsOpen((v) => !v)}
              >
                <span className="try-langs-trigger-main">
                  <span className="try-langs-trigger-label">{copy.langsPick}</span>
                  <span className="try-langs-trigger-value">{langsSummary}</span>
                </span>
                <span className="try-langs-trigger-meta">
                  <span className="try-langs-count">
                    {targetLangs.length}/{subtitleLangs.length}
                  </span>
                  <span className="try-langs-chevron" aria-hidden="true">
                    ▾
                  </span>
                </span>
              </button>
              {langsOpen ? (
                <>
                  <button
                    type="button"
                    className="try-langs-scrim"
                    aria-label={copy.langsDone}
                    onClick={() => setLangsOpen(false)}
                  />
                  <div
                    className="try-langs-bubble try-langs-select"
                    role="listbox"
                    aria-multiselectable="true"
                    aria-label={copy.langsSection}
                  >
                    <span className="try-langs-bubble-handle" aria-hidden="true" />
                    <div className="try-langs-tools">
                      <button
                        type="button"
                        className={`try-langs-fav${favOnly ? " is-on" : ""}`}
                        aria-pressed={favOnly}
                        disabled={submitting}
                        title="app 要求的 20 种字幕语言(标准集)"
                        onClick={() => setFavOnly((v) => !v)}
                      >
                        <span aria-hidden="true">★</span> 收藏
                      </button>
                    </div>
                    <div className="try-langs-search">
                      <input
                        ref={langsSearchRef}
                        type="search"
                        value={langsQuery}
                        disabled={submitting}
                        placeholder={copy.langsSearch}
                        aria-label={copy.langsSearch}
                        autoComplete="off"
                        onChange={(e) => setLangsQuery(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Escape") setLangsOpen(false);
                        }}
                      />
                    </div>
                    <div className="try-langs-list" role="group" aria-label={copy.langsSection}>
                      {favOnly && (
                        <p className="try-langs-favhead">
                          <span aria-hidden="true">★</span> 收藏 · 标准 20 语
                        </p>
                      )}
                      {langsFiltered.length === 0 ? (
                        <p className="try-langs-empty">{copy.langsEmpty}</p>
                      ) : (
                        langsFiltered.map((code) => {
                          const on = targetLangs.includes(code);
                          return (
                            <button
                              key={code}
                              type="button"
                              role="option"
                              aria-selected={on}
                              className={`try-langs-option${on ? " is-on" : ""}`}
                              disabled={submitting}
                              onClick={() => toggleLang(code)}
                            >
                              <span className="try-langs-option-main">
                                {favOnly && (
                                  <span className="try-langs-star" aria-hidden="true">
                                    ★
                                  </span>
                                )}
                                <em>{subtitleLangName(code)}</em>
                                <small>{code}</small>
                              </span>
                              <span className="try-langs-check" aria-hidden="true">
                                {on ? "✓" : ""}
                              </span>
                            </button>
                          );
                        })
                      )}
                    </div>
                    <div className="try-langs-bubble-bar">
                      <button
                        type="button"
                        className="try-lang-action"
                        disabled={submitting || allLangsSelected}
                        onClick={() => setTargetLangs([...subtitleLangs])}
                      >
                        {copy.langsSelectAll}
                      </button>
                      <button
                        type="button"
                        className="try-lang-action"
                        disabled={submitting || targetLangs.length === 0}
                        onClick={() => setTargetLangs([])}
                      >
                        {copy.langsClear}
                      </button>
                      <button
                        type="button"
                        className="try-lang-action try-lang-done"
                        onClick={() => setLangsOpen(false)}
                      >
                        {copy.langsDone}
                      </button>
                    </div>
                  </div>
                </>
              ) : null}
            </div>
            {targetLangs.length === 0 ? (
              <p className="try-error">{copy.langsNeedOne}</p>
            ) : cachedDone ? (
              <p className="try-frames-hint" role="status">
                {copy.intentCached}
              </p>
            ) : null}
          </section>
        ) : null}

        <div className="try-actions">
          <p className="try-intent" role="status">
            {plannedIntentText}
          </p>
          <div className="try-actions-buttons">
            <button
              type="button"
              className="watch-btn secondary try-reset"
              onClick={resetForm}
              disabled={submitting}
            >
              {copy.reset}
            </button>
            <button
              type="submit"
              className="watch-btn try-submit"
              disabled={
                submitting ||
                Boolean(linkRangeError) ||
                sourceItems.length === 0 ||
                !hasAnyModule ||
                ((wantTranslate || wantNotes) && targetLangs.length === 0) ||
                concatMissingRanges ||
                (plannedIntent === "noop" && sourceItems.length <= 1) ||
                (tab === "url" && cookiesBlockSubmit)
              }
            >
              {submitLabel}
            </button>
          </div>
          {batchQueued > 1 ? (
            <p className="try-hint try-batch-queued" role="status">
              {fillCopy(copy.batchQueued, { n: batchQueued })}
            </p>
          ) : null}
        </div>
      </form>

      {err ? <p className="try-error">{err}</p> : null}

          {dhConfirm ? (
            <DehardsubConfirmModal
              previewSrc={dhConfirm.previewSrc}
              width={dhConfirm.width}
              height={dhConfirm.height}
              boxes={dhConfirm.boxes}
              dynamicWatermarks={dhConfirm.dynamicWatermarks}
              loading={dhConfirm.loading}
              error={dhConfirm.error}
              onCancel={() => {
                setDhConfirm(null);
                setSubmitting(false);
              }}
              onConfirm={onDehardsubConfirm}
            />
          ) : null}
        </div>
      ) : null}

      {workView === "active" ? (
        <section
          id="try-panel-active"
          role="tabpanel"
          aria-labelledby="try-tab-active"
          className="try-view-pane"
          aria-label={copy.viewActive}
        >
      {activeGroups.length > 0 ? (
        <div className="try-batch-jobs-wrap">
          <div className="try-batch-jobs-head">
            <span>{copy.currentJobsTitle}</span>
            <span className="try-batch-jobs-count">{activeGroups.length}</span>
            {batchCounts.total > 0 ? (
              <span className="try-batch-jobs-summary">
                {fillCopy(copy.batchSummary, batchCounts)}
              </span>
            ) : null}
            <button
              type="button"
              className="watch-btn secondary"
              disabled={historyRefreshing}
              onClick={() => {
                void refreshHistory();
                for (const j of currentJobs) void loadJobDetail(j.job_id, true);
              }}
            >
              {copy.historyRefresh}
            </button>
            {hasActiveBatch ? (
              <button
                type="button"
                className="watch-btn secondary try-batch-queue-btn"
                onClick={() => void toggleQueuePause()}
              >
                {queuePaused ? copy.queueResume : copy.queuePause}
              </button>
            ) : null}
            <button
              type="button"
              className="watch-btn secondary try-batch-toggle"
              aria-expanded={batchOpen}
              onClick={() => setBatchOpen((v) => !v)}
            >
              {batchOpen ? copy.collapse : copy.expand}
            </button>
          </div>
          {queuePaused && hasActiveBatch && batchOpen ? (
            <p className="try-hint try-queue-paused">{copy.queuePaused}</p>
          ) : null}
          <ul className="try-history-list try-active-groups" aria-label={copy.currentJobsTitle} hidden={!batchOpen}>
            {activeGroups.map((group) => {
              const gOpen = expandedGroupKeys.has(group.key);
              const statusChips = groupStatusChips(group.jobs, copy);
              const lead = groupLeadJob(group.jobs);
              const leadStage = stageLabel(copy, lead?.progress?.stage);
              const leadDetail = progressDetail(copy, lead?.progress);
              const leadPct = Math.round(
                group.jobs.reduce((s, j) => s + jobEffectivePercent(j), 0) / group.jobs.length
              );
              const showProgress = Boolean(
                lead?.progress &&
                  (lead.status === "pending" || lead.status === "processing")
              );
              const cancelTarget = group.jobs.find(
                (j) => j.status === "pending" || j.status === "processing"
              );
              return (
                <li key={group.key} className={`try-history-group${gOpen ? " detail-open" : ""}`}>
                  <div className="try-history-group-head">
                    <button
                      type="button"
                      className="try-history-group-toggle"
                      aria-expanded={gOpen}
                      onClick={() => toggleGroup(group.key)}
                    >
                      <span className="try-history-group-chevron" aria-hidden="true">
                        {gOpen ? "▾" : "▸"}
                      </span>
                      <span className="try-history-group-label" title={group.label}>
                        {group.label}
                      </span>
                      {group.source ? (
                        <span className="try-history-group-source" title={group.source}>
                          {group.source}
                        </span>
                      ) : null}
                      {statusChips.length ? (
                        <span className="try-history-group-statuses">
                          {statusChips.map((chip) => (
                            <span
                              key={chip.status}
                              className={`try-batch-jobs-badge ${badgeClass(chip.status)}`}
                            >
                              {chip.label}
                            </span>
                          ))}
                        </span>
                      ) : null}
                      <span className="try-history-group-tag">{copy.historyGroupTag}</span>
                      <span className="try-history-group-count">
                        {fillCopy(copy.historyGroupCount, { n: group.jobs.length })}
                      </span>
                      <span className="try-history-group-action">
                        {gOpen ? copy.collapse : copy.expand}
                      </span>
                    </button>
                    <div className="try-history-group-actions">
                      {cancelTarget ? (
                        <button
                          type="button"
                          className="watch-btn secondary try-history-group-btn"
                          disabled={jobActionBusy === cancelTarget.job_id}
                          onClick={() => void runJobAction(cancelTarget.job_id, "cancel")}
                        >
                          {copy.jobCancel}
                        </button>
                      ) : null}
                      {localOpenButtons(
                        lead?.job_id,
                        "try-history-group-btn",
                        lead ? firstProductRel(lead.job_id) : null
                      )}
                    </div>
                  </div>
                  {showProgress && !gOpen ? (
                    <div className="try-batch-job-progress">
                      <div
                        className="try-progress-bar"
                        role="progressbar"
                        aria-valuenow={leadPct}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-label={leadStage}
                      >
                        <div
                          className="try-progress-fill"
                          style={{ width: `${Math.max(leadPct, 2)}%` }}
                        />
                      </div>
                      <p className="try-batch-job-progress-meta">
                        <span>{fillCopy(copy.progressNow, { stage: leadStage })}</span>
                        {leadDetail ? <span>{leadDetail}</span> : null}
                        <span>{leadPct}%</span>
                        <PackProgressEtaSpan
                          groupKey={group.key}
                          jobs={group.jobs}
                          copy={copy}
                          trackRef={etaTrackRef}
                        />
                      </p>
                    </div>
                  ) : null}
                  {gOpen ? (
                    <ul className="try-history-group-jobs">
                      {group.jobs.map((j) => {
                        const wf = workflowLabel(copy, j.workflow);
                        const laneTag =
                          j.lane === "media"
                            ? copy.workflowRailMediaLane
                            : j.lane === "content"
                              ? copy.workflowRailContentLane
                              : "";
                        const label = [wf, laneTag].filter(Boolean).join(" · ") || String(j.job_id);
                        const stage = stageLabel(copy, j.progress?.stage);
                        const detail = progressDetail(copy, j.progress);
                        const pct = j.progress?.percent ?? 0;
                        const rowProgress =
                          Boolean(j.progress) &&
                          (j.status === "pending" || j.status === "processing");
                        const canRetry = canRetryStatus(j.status);
                        const jobDetail = jobDetails[j.job_id];
                        const detailOpen = expandedJobIds.has(j.job_id);
                        const hasPack = Boolean(jobDetail?.pack_tasks?.length);
                        return (
                          <li key={j.job_id} className={`try-history-item${detailOpen ? " detail-open" : ""}`}>
                            <div className="try-history-item-head">
                              <span className="try-history-item-label" title={label}>
                                {label}
                              </span>
                              <span className={`try-batch-jobs-badge ${badgeClass(j.status)}`}>
                                {jobStatusLabel(copy, j.status)}
                              </span>
                              <div className="try-batch-job-actions">
                                <button
                                  type="button"
                                  className="watch-btn secondary try-batch-job-btn"
                                  aria-expanded={detailOpen}
                                  onClick={() => toggleJobDetail(j.job_id)}
                                >
                                  {detailOpen ? copy.collapse : copy.expand}
                                </button>
                                {canRetry ? (
                                  <button
                                    type="button"
                                    className="watch-btn secondary try-batch-job-btn"
                                    disabled={jobActionBusy === j.job_id}
                                    onClick={() => void runJobAction(j.job_id, "retry")}
                                  >
                                    {copy.jobRetry}
                                  </button>
                                ) : null}
                                {localOpenButtons(
                                  j.job_id,
                                  "try-batch-job-btn",
                                  firstProductRel(j.job_id)
                                )}
                              </div>
                            </div>
                            {rowProgress ? (
                              <div className="try-batch-job-progress">
                                <div
                                  className="try-progress-bar"
                                  role="progressbar"
                                  aria-valuenow={pct}
                                  aria-valuemin={0}
                                  aria-valuemax={100}
                                  aria-label={stage}
                                >
                                  <div
                                    className="try-progress-fill"
                                    style={{ width: `${Math.max(pct, 2)}%` }}
                                  />
                                </div>
                                <p className="try-batch-job-progress-meta">
                                  <span>{fillCopy(copy.progressNow, { stage })}</span>
                                  {detail ? <span>{detail}</span> : null}
                                  <span>{pct}%</span>
                                  <ProgressEtaSpan
                                    trackKey={`job:${j.job_id}`}
                                    pct={jobEffectivePercent(j)}
                                    copy={copy}
                                    trackRef={etaTrackRef}
                                  />
                                </p>
                              </div>
                            ) : null}
                            {j.error && canRetry ? (
                              <p className="try-error try-batch-job-error">{stripAnsi(j.error)}</p>
                            ) : null}
                            {detailOpen ? (
                              <div className="try-batch-job-detail">
                                {detailLoading.has(j.job_id) && !jobDetail ? (
                                  <p className="try-hint">{copy.detailLoading}</p>
                                ) : hasPack ? (
                                  <>
                                    {jobDetail?.pack_zip_url ? (
                                      <p className="try-pack-zip">
                                        <a href={assetHref(jobDetail.pack_zip_url)} download>
                                          {copy.packZipDownload}
                                        </a>
                                      </p>
                                    ) : null}
                                    {renderPackTasks(jobDetail?.pack_tasks || [])}
                                  </>
                                ) : (
                                  <p className="try-hint">{copy.detailEmpty}</p>
                                )}
                              </div>
                            ) : null}
                          </li>
                        );
                      })}
                    </ul>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </div>
      ) : (
        <p className="try-view-empty">{copy.viewActiveEmpty}</p>
      )}
        </section>
      ) : null}

      {workView === "done" ? (
        <section
          id="try-panel-done"
          role="tabpanel"
          aria-labelledby="try-tab-done"
          className="try-view-pane"
          aria-label={copy.viewDone}
        >
          <div className="try-view-pane-head">
            <div className="try-view-pane-head-title">
              <span className="try-view-pane-head-mark" aria-hidden="true">
                ✓
              </span>
              <span className="try-view-pane-head-label">{copy.historyTitle}</span>
              <span className="try-batch-jobs-count">{doneGroups.length}</span>
            </div>
            <button
              type="button"
              className="watch-btn secondary try-view-refresh-btn"
              disabled={historyRefreshing}
              onClick={() => {
                void refreshHistory();
                for (const id of expandedJobIds) void loadJobDetail(id, true);
              }}
            >
              <span className="try-view-refresh-icon" aria-hidden="true">
                ↻
              </span>
              {historyRefreshing ? copy.historyRefreshing : copy.historyRefresh}
            </button>
          </div>
          {doneJobs.length === 0 ? (
            <p className="try-view-empty">{copy.viewDoneEmpty}</p>
          ) : (
            <ul className="try-history-list">
              {doneGroups.map((group) => {
                const gOpen = expandedGroupKeys.has(group.key);
                const statusChips = groupStatusChips(group.jobs, copy);
                const lead = group.jobs[0];
                return (
                  <li key={group.key} className={`try-history-group${gOpen ? " detail-open" : ""}`}>
                    <div className="try-history-group-head">
                      <button
                        type="button"
                        className="try-history-group-toggle"
                        aria-expanded={gOpen}
                        onClick={() => toggleGroup(group.key)}
                      >
                        <span className="try-history-group-chevron" aria-hidden="true">
                          {gOpen ? "▾" : "▸"}
                        </span>
                        <span className="try-history-group-label" title={group.label}>
                          {group.label}
                        </span>
                        {group.source ? (
                          <span className="try-history-group-source" title={group.source}>
                            {group.source}
                          </span>
                        ) : null}
                        {statusChips.length ? (
                          <span className="try-history-group-statuses">
                            {statusChips.map((chip) => (
                              <span
                                key={chip.status}
                                className={`try-batch-jobs-badge ${badgeClass(chip.status)}`}
                              >
                                {chip.label}
                              </span>
                            ))}
                          </span>
                        ) : null}
                        <span className="try-history-group-tag">{copy.historyGroupTag}</span>
                        <span className="try-history-group-count">
                          {fillCopy(copy.historyGroupCount, { n: group.jobs.length })}
                        </span>
                        <span className="try-history-group-action">
                          {gOpen ? copy.collapse : copy.expand}
                        </span>
                      </button>
                      <div className="try-history-group-actions">
                        <button
                          type="button"
                          className="watch-btn secondary try-history-group-btn"
                          disabled={groupActionBusy === group.key}
                          onClick={() =>
                            void runBatchAction(
                              group.key,
                              group.jobs.map((j) => j.job_id),
                              group.label,
                              "retry"
                            )
                          }
                        >
                          {copy.jobRetry}
                        </button>
                        <button
                          type="button"
                          className="watch-btn secondary try-history-group-btn danger"
                          disabled={groupActionBusy === group.key}
                          onClick={() =>
                            void runBatchAction(
                              group.key,
                              group.jobs.map((j) => j.job_id),
                              group.label,
                              "delete"
                            )
                          }
                        >
                          {copy.jobDelete}
                        </button>
                        {localOpenButtons(
                          lead?.job_id,
                          "try-history-group-btn",
                          lead ? firstProductRel(lead.job_id) : null
                        )}
                      </div>
                    </div>
                    {gOpen ? (
                      <ul className="try-history-group-jobs">
                        {group.jobs.map((j) => {
                          const wf = workflowLabel(copy, j.workflow);
                          const isManual = j.priority === "normal";
                          const label = [doneJobTitle(j, locale), wf].filter(Boolean).join(" · ");
                          const hDetail = jobDetails[j.job_id];
                          const hOpen = expandedJobIds.has(j.job_id);
                          const canRetry = canRetryStatus(j.status);
                          const notesPath = j.path || hDetail?.path;
                          return (
                            <li key={j.job_id} className={`try-history-item${hOpen ? " detail-open" : ""}`}>
                              <div className="try-history-item-head">
                                <span className="try-history-item-label" title={label}>
                                  {label}
                                  {isManual ? (
                                    <span className="try-history-manual">{copy.historyManualTag}</span>
                                  ) : null}
                                </span>
                                <span className={`try-batch-jobs-badge ${badgeClass(j.status)}`}>
                                  {jobStatusLabel(copy, j.status)}
                                </span>
                                <div className="try-batch-job-actions">
                                  <button
                                    type="button"
                                    className="watch-btn secondary try-batch-job-btn"
                                    aria-expanded={hOpen}
                                    onClick={() => toggleJobDetail(j.job_id)}
                                  >
                                    {hOpen ? copy.collapse : copy.expand}
                                  </button>
                                  {canRetry ? (
                                    <button
                                      type="button"
                                      className="watch-btn secondary try-batch-job-btn"
                                      disabled={jobActionBusy === j.job_id}
                                      onClick={() => void runJobAction(j.job_id, "retry")}
                                    >
                                      {copy.jobRetry}
                                    </button>
                                  ) : null}
                                  <button
                                    type="button"
                                    className="watch-btn secondary try-batch-job-btn danger"
                                    disabled={groupActionBusy === `job-${j.job_id}`}
                                    onClick={() =>
                                      void runBatchAction(
                                        `job-${j.job_id}`,
                                        [j.job_id],
                                        label,
                                        "delete"
                                      )
                                    }
                                  >
                                    {copy.jobDelete}
                                  </button>
                                  {localOpenButtons(
                                    j.job_id,
                                    "try-batch-job-btn",
                                    firstProductRel(j.job_id)
                                  )}
                                </div>
                              </div>
                              {j.updated_sec_ago != null ? (
                                <p className="try-history-meta">
                                  <span>
                                    {fillCopy(copy.historyUpdatedAgo, { n: j.updated_sec_ago })}
                                  </span>
                                </p>
                              ) : null}
                              {isCompletedStatus(j.status) && notesPath ? (
                                <p className="try-batch-job-done">
                                  <Link href={localePath(locale, notesPath)}>{copy.openNotes}</Link>
                                </p>
                              ) : null}
                              {j.error && canRetry ? (
                                <p className="try-error try-batch-job-error">{stripAnsi(j.error)}</p>
                              ) : null}
                              {hOpen ? (
                                <div className="try-batch-job-detail">
                                  {detailLoading.has(j.job_id) && !hDetail ? (
                                    <p className="try-hint">{copy.detailLoading}</p>
                                  ) : hDetail?.pack_tasks?.length ? (
                                    <>
                                      {hDetail.pack_zip_url ? (
                                        <p className="try-pack-zip">
                                          <a href={assetHref(hDetail.pack_zip_url)} download>
                                            {copy.packZipDownload}
                                          </a>
                                        </p>
                                      ) : null}
                                      {renderPackTasks(hDetail.pack_tasks)}
                                    </>
                                  ) : (
                                    <p className="try-hint">{copy.detailEmpty}</p>
                                  )}
                                </div>
                              ) : null}
                            </li>
                          );
                        })}
                      </ul>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      ) : null}

      {workView === "new" && statusDrawerOpen && packTasksList ? (
        <div
          className="try-detail-drawer"
          onClick={(e) => {
            if (e.target === e.currentTarget) setStatusDrawerOpen(false);
          }}
        >
          <aside
            className="try-detail-panel"
            role="dialog"
            aria-modal="true"
            aria-label={copy.detailTitle}
          >
            <div className="try-detail-head">
              <h2>{copy.detailTitle}</h2>
              <button
                type="button"
                className="try-detail-close"
                aria-label={copy.collapse}
                onClick={() => setStatusDrawerOpen(false)}
              >
                ×
              </button>
            </div>
            <div className="try-detail-body">{packTasksList}</div>
          </aside>
        </div>
      ) : null}
    </div>
  );
}
