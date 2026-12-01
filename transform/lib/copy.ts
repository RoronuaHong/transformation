import type { Locale } from "./locales";

export type FeedCopy = {
  kicker: string;
  headline: string;
  lede: string;
  cta: string;
  empty: string;
  searchPlaceholder: string;
  colTitle: string;
  colPlatform: string;
  colTopic: string;
  colHighlights: string;
  colPoints: string;
  colAction: string;
  pagePrev: string;
  pageNext: string;
  pageStatus: string;
  perPage: string;
  noResults: string;
};

export type ArticleCopy = {
  notes: string;
  overview: string;
  openNotes: string;
  closeNotes: string;
  focuses: string;
  keyPoints: string;
  hardPoints: string;
  source: string;
  feed: string;
  captions: string;
    downloadCaptions: string;
    downloadNotes: string;
    downloadClips: string;
  downloadClipItem: string;
  downloadClipFile: string;
  previewClip: string;
  viewFrame: string;
  mediaPreview: string;
  mediaOpen: string;
  mediaGifKind: string;
  mediaTabClip: string;
  mediaBack: string;
  mediaCount: string;
  clipsEmpty: string;
  segmentCaptions: string;
  downloadSegmentCaptions: string;
  disclaimer: string;
  watchYoutube: string;
  watchBilibili: string;
  watchDouyin: string;
  unlock: string;
  unlocking: string;
  lockedHint: string;
  morePoints: string;
  remixPlay: string;
  dehardsubPlay?: string;
};

export type NavCopy = {
  language: string;
  brand: string;
  workbench: string;
  feed: string;
  ask: string;
  hub: string;
  crawler: string;
  menu: string;
  themeLight: string;
  themeDark: string;
  themeToLight: string;
  themeToDark: string;
};

export type TryCopy = {
  kicker: string;
  headline: string;
  lede: string;
  tabUrl: string;
  tabUpload: string;
  urlLabel: string;
  urlPlaceholder: string;
  urlHint: string;
  urlsParsed: string;
  urlsInvalid: string;
  sessionidLabel: string;
  sessionidPlaceholder: string;
  cookiesOk: string;
  cookiesNeed: string;
  cookiesHint: string;
  cookiesPlatformTitle: string;
  cookiesPlatformRequired: string;
  cookiesPlatformOptional: string;
  cookiesPlatformSoft: string;
  cookiesPlatformReady: string;
  cookiesBlockBatch: string;
  cookiesLocalDetected: string;
  batchQueued: string;
  viewTabsLabel: string;
  viewNew: string;
  viewActive: string;
  viewActiveEmpty: string;
  viewDone: string;
  viewDoneEmpty: string;
  batchJobsTitle: string;
  currentJobsTitle: string;
  batchSummary: string;
  historyTitle: string;
  historyEmpty: string;
  historyRefresh: string;
  historyRefreshing: string;
  historyManualTag: string;
  historyUpdatedAgo: string;
  historyGroupTag: string;
  historyGroupCount: string;
  progressNow: string;
  progressEta: string;
  etaSeconds: string;
  etaMinutes: string;
  etaHours: string;
  expand: string;
  collapse: string;
  detailTitle: string;
  detailLoading: string;
  detailEmpty: string;
  jobCancel: string;
  jobRetry: string;
  jobDelete: string;
  jobDeleteConfirm: string;
  openFile: string;
  openFolder: string;
  queuePause: string;
  queueResume: string;
  queuePaused: string;
  modulesSection: string;
  moduleTranslate: string;
  moduleNotes: string;
  moduleClips: string;
  modulesHint: string;
  sourceSection: string;
  langsSection: string;
  langsHint: string;
  langsSelectAll: string;
  langsClear: string;
  langsNeedOne: string;
  langsPick: string;
  langsDone: string;
  langsSearch: string;
  langsEmpty: string;
  langsAllLabel: string;
  intentFull: string;
  intentPost: string;
  intentClips: string;
  intentMedia: string;
  intentPostproc: string;
  intentNoop: string;
  intentCached: string;
  mediaSection: string;
  fileLabel: string;
  submit: string;
  reset: string;
  submitting: string;
  processing: string;
  busy: string;
  queueAhead: string;
  queuePosition: string;
  statusPending: string;
  statusProcessing: string;
  statusDone: string;
  statusPublished: string;
  statusPartial: string;
  statusFailed: string;
  statusCancelled: string;
  stepLangChips: string;
  stepRetry: string;
  stepsSummary: string;
  waitingDeps: string;
  laneFull: string;
  openNotes: string;
  hint: string;
  apiDown: string;
  progressActive: string;
  progressStale: string;
  stageQueued: string;
  stageDownload: string;
  stageTranscribe: string;
  stageTranslate: string;
  stageNotes: string;
  stageLocalize: string;
  stageGif: string;
  stageExport: string;
  stageDone: string;
  stageFailed: string;
  stageCancelled: string;
  progressLangs: string;
  alreadyDone: string;
  framesLabel: string;
  framesAuto: string;
  framesNone: string;
  framesGif: string;
  framesJpg: string;
  gifRangesLabel: string;
  gifSecLabel: string;
  videoDurationHint: string;
  framesHint: string;
  framesBlockTitle: string;
  gifAdd: string;
  gifTooLong: string;
  clipsBlockTitle: string;
  clipsLabel: string;
  clipsStart: string;
  clipsEnd: string;
  clipsAdd: string;
  clipsRemove: string;
  clipsHint: string;
  clipsNeedBoth: string;
  clipsEndAfterStart: string;
  clipsOverDuration: string;
  clipsInvalidNumber: string;
  clipsTooLong: string;
  linkMediaTitle: string;
  linkMediaOverride: string;
  linkMediaExpand: string;
  linkMediaCollapse: string;
  linkMediaUseGlobal: string;
  filesHint: string;
  filesParsed: string;
  filesNeedOne: string;
  filesDropTitle: string;
  filesDropBrowse: string;
  filesDropTypes: string;
  filesClear: string;
  defaultsTitle: string;
  applyDefaultsAll: string;
  workflowMediaHint: string;
  workflowMediaEmpty: string;
  workflowRailSource: string;
  workflowRailTranslate: string;
  workflowRailNotes: string;
  workflowRailClips: string;
  workflowRailDehardsub: string;
  workflowRailDeblur: string;
  workflowRailEnhance: string;
  workflowRailCompress: string;
  workflowRailConcat: string;
  workflowRailRemix: string;
  /** Short rail badge when remix is gated (AI remake redesign). */
  workflowRailRemixSoon: string;
  workflowRailPublish: string;
  workflowRailLangs: string;
  workflowRailSoon: string;
  workflowRailHint: string;
  workflowRailContentLane: string;
  workflowRailMediaLane: string;
  inputFromLabel: string;
  inputFromAuto: string;
  inputFromSource: string;
  enhanceSection: string;
  enhanceHint: string;
  enhanceStrength: string;
  enhanceLight: string;
  enhanceMedium: string;
  enhanceStrong: string;
  compressSection: string;
  compressHint: string;
  compressHeight: string;
  compressKeep: string;
  compressCrf: string;
  concatHint: string;
  concatNeedTwo: string;
  remixSection: string;
  remixHint: string;
  derivedTitle: string;
  packZipDownload: string;
  packageSection: string;
  packageCourse: string;
  packageCourseHint: string;
  packageRemix: string;
  packageRemixHint: string;
  packageAdvanced: string;
  packageAdvancedHint: string;
  packageDailyHint: string;
  packageShowAdvanced: string;
  kpFillFromNotes: string;
  kpFillBusy: string;
  kpFillNeedJob: string;
  kpFillFailed: string;
  kpFillEmpty: string;
  derivedEnhance: string;
  derivedCompress: string;
  derivedConcat: string;
  derivedRemix: string;
  derivedRemixVtt: string;
  stageEnhance: string;
  stageCompress: string;
  stageConcat: string;
  stageRemix: string;
  stagePublish: string;
  clipsSection: string;
  accountsSection: string;
  accountsHint: string;
  accountBind: string;
  accountUnbind: string;
  accountValid: string;
  accountInvalid: string;
  accountUnbound: string;
  accountSecret: string;
  accountLabel: string;
  accountId: string;
  accountDouyin: string;
  accountKuaishou: string;
  accountNeedBind: string;
  publishSection: string;
  publishHint: string;
  derivedPublish: string;
};

export type AskCopy = {
  lede: string;
  placeholder: string;
};

export type HubCopy = {
  kicker: string;
  headline: string;
  lede: string;
  searchPh: string;
  all: string;
  kindImages: string;
  kindVideos: string;
  kindDocs: string;
  kindAudio: string;
  fSilent: string;
  fGif: string;
  fRaw: string;
  fSubs: string;
  fTranslate: string;
  fPdf: string;
  fDoc: string;
  fText: string;
  fSheet: string;
  fSlide: string;
  fData: string;
  kindProject: string;
  kindVector: string;
  kindModel3d: string;
  kindFont: string;
  kindOther: string;
  formFilter: string;
  topicFilter: string;
  usageFilter: string;
  formAll: string;
  formUnclassified: string;
  uploadForm: string;
  uploadTopics: string;
  uploadUsage: string;
  upload: string;
  refresh: string;
  openCrop: string;
  openAgent: string;
  agentHeadline: string;
  agentLede: string;
  agentPh: string;
  agentSend: string;
  agentStop: string;
  agentNew: string;
  agentBack: string;
  agentRunning: string;
  agentEmpty: string;
  agentNoModel: string;
  agentHint: string;
  agentAttach: string;
  agentAttachHint: string;
  agentAttachFail: string;
  agentUploadRejected: string;
  agentUploading: string;
  agentDefaultImgAsk: string;
  agentDefaultVidAsk: string;
  agentSugCover: string;
  agentSugDupes: string;
  agentSugMaintain: string;
  agentSugSegment: string;
  agentSugCoverTask: string;
  agentSugDupesTask: string;
  agentSugMaintainTask: string;
  agentSugSegmentTask: string;
  agentOnline: string;
  agentOffline: string;
  agentChats: string;
  agentUntitled: string;
  agentDeleteThread: string;
  empty: string;
  emptyHint: string;
  loading: string;
  statTotal: string;
  tags: string;
  mediaType: string;
  uploadDefaults: string;
  uploadDefaultsHint: string;
  formPickSearch: string;
  formPickEmpty: string;
  filterSearch: string;
  filterSort: string;
  sysTags: string;
  clear: string;
  save: string;
  close: string;
  del: string;
  copyPath: string;
  openFile: string;
  typeSize: string;
  path: string;
  missing: string;
  prev: string;
  next: string;
  pageOf: string;
  loadMore: string;
  modeAuto: string;
  modeLex: string;
  modeSem: string;
  sortDefault: string;
  sortNewest: string;
  sortName: string;
  sortSize: string;
  hitOf: string;
  saved: string;
  deleted: string;
  uploadSummary: string;
  asideFilter: string;
  asideCollapse: string;
  asideExpand: string;
  more: string;
  searchMode: string;
  gridAuto: string;
  gridTwo: string;
  gridOne: string;
  uploading: string;
  pendingBadge: string;
  tooLarge: string;
  error: string;
  backendHint: string;
  hitReason: string;
  hitBadgeSpeech: string;
  hitBadgeFrame: string;
  hitBadgeSim: string;
  hitShot: string;
  zoomTitle: string;
  img1to1: string;
  imgFit: string;
  missingStep: string;
  reviewedYes: string;
  reviewedNo: string;
  readyYes: string;
  readyNo: string;
  readyReason: string;
  exportTitle: string;
  exportPickLang: string;
  bulkExport: string;
  bulkExportHint: string;
  exportOnlySource: string;
  exportPlan: string;
  exportConfirm: string;
  exportDownload: string;
  exportResult: string;
  subsTitle: string;
  subsLang: string;
  subsCues: string;
  subsDuration: string;
  subsFilter: string;
  subsCopyText: string;
  subsDownload: string;
  subsLinkedVideo: string;
  subsSeekHint: string;
  subsLoadErr: string;
  copied: string;
  pvTitle: string;
  pvLoading: string;
  pvError: string;
  pvEmpty: string;
  pvEncoding: string;
  pvChars: string;
  pvLines: string;
  pvWrap: string;
  pvMore: string;
  pvTruncated: string;
  pvTableHint: string;
  pvHexTitle: string;
  pvPdfFallback: string;
  pvFontSample: string;
  pvMediaErr: string;
  pvOpenHint: string;
  pvReasonSvg: string;
  pvReasonImage: string;
  pvReasonMedia: string;
  pvReasonOffice: string;
  pvReasonLegacyOffice: string;
  pvReasonRtf: string;
  pvReasonActive: string;
  pvReasonSniffed: string;
  pvReasonNoRenderer: string;
  pvReasonParseErr: string;
  favorite: string;
  unfavorite: string;
  favOnly: string;
  select: string;
  selCount: string;
  selectAll: string;
  clearSel: string;
  favMany: string;
  delMany: string;
  deletedMany: string;
  dropUpload: string;
  batch: string;
  selHint: string;
  collMode: string;
  collModeHint: string;
  collFlat: string;
  collSection: string;
  collLooseSection: string;
  collEmpty: string;
  collLooseEmpty: string;
  collTitle: string;
  collCount: string;
  collExpand: string;
  collCollapse: string;
  collFilterJob: string;
  collSelectAll: string;
  collDeselectAll: string;
  collSubsPack: string;
  collAlbumTitle: string;
  addToAlbum: string;
  addToAlbumHint: string;
  albumNew: string;
  albumNamePh: string;
  albumCreate: string;
  albumAdded: string;
  albumEmpty: string;
  albumMine: string;
  albumRename: string;
  albumRenamePh: string;
  albumRenamed: string;
  albumDelete: string;
  albumDeleteConfirm: string;
  albumDeleted: string;
  jobDissolve: string;
  jobDissolveConfirm: string;
  leaveColl: string;
  leaveCollHint: string;
  leaveCollEmpty: string;
  leaveCollConfirm: string;
  leftColl: string;
  collManage: string;
  moveMany: string;
  moveManyHint: string;
  moveForm: string;
  movedMany: string;
  bulkWorking: string;
  exitSelect: string;
};

export type UiCopy = {
  feed: FeedCopy;
  article: ArticleCopy;
  nav: NavCopy;
  try: TryCopy;
  ask: AskCopy;
  hub: HubCopy;
};

const en: UiCopy = {
  feed: {
    kicker: "Library",
    headline: "Published video notes",
    lede: "Browse videos that have been transcribed, translated, and exported.",
    cta: "Open notes",
    empty: "No published notes yet. Process a video on the home page.",
    searchPlaceholder: "Search title, topic, or key points…",
    colTitle: "Title",
    colPlatform: "Platform",
    colTopic: "Topic",
    colHighlights: "Highlights",
    colPoints: "Points",
    colAction: "Action",
    pagePrev: "Previous",
    pageNext: "Next",
    pageStatus: "{from}–{to} of {total}",
    perPage: "Per page",
    noResults: "No notes match your search.",
  },
  article: {
    notes: "Notes",
    overview: "Overview",
    openNotes: "Open notes",
    closeNotes: "Close",
    focuses: "Core points",
    keyPoints: "Key points",
    hardPoints: "Watch-outs",
    source: "Source",
    feed: "Library",
    captions: "Line-by-line captions",
    downloadCaptions: "Download captions (.srt)",
    downloadNotes: "Download notes",
    downloadClips: "Download MP4 clips",
    downloadClipItem: "Clip",
    downloadClipFile: "Download",
    previewClip: "Preview",
    viewFrame: "Click to view",
    mediaPreview: "Media",
    mediaOpen: "View media",
    mediaGifKind: "GIF",
    mediaTabClip: "MP4",
    mediaBack: "Back to list",
    mediaCount: "{n} items",
    clipsEmpty:
      "No MP4 clips yet. On the home page, fill Block 2 start/end seconds (e.g. 10→20), then generate. Block 1 GIF length does not create downloads here.",
    segmentCaptions: "Captions in this clip",
    downloadSegmentCaptions: "Download clip captions (.srt)",
    disclaimer:
      "This site publishes written notes and short step clips only. We do not host the full original video. Watch the full demo on the source platform.",
    watchYoutube: "Watch on YouTube",
    watchBilibili: "Watch on Bilibili",
    watchDouyin: "Watch on Douyin",
    unlock: "Watch a short ad to unlock full notes",
    unlocking: "Ad playing",
    lockedHint: "Core points and watch-outs unlock after the ad.",
    morePoints: "{n} more points",
    remixPlay: "9:16 vertical pack (captions overlay, not burned in)",
    dehardsubPlay: "Cleaned video (captions removed)",
  },
  nav: {
    language: "Language",
    brand: "Vitual",
    workbench: "Crop",
    feed: "Library",
    ask: "Ask",
    hub: "Materials",
    crawler: "Collect",
    menu: "Menu",
    themeLight: "Light",
    themeDark: "Dark",
    themeToLight: "Switch to light",
    themeToDark: "Switch to dark",
  },
  try: {
    kicker: "Batch workflow",
    headline: "Add links or files, then set clips per item",
    lede: "Paste multiple links or upload several videos. Each item gets its own GIF/MP4 ranges, then multilingual notes. Bilibili, YouTube, Douyin, or local mp4/mov — usually 30–90 minutes per item.",
    tabUrl: "Paste links",
    tabUpload: "Upload files",
    urlLabel: "Video links",
    urlPlaceholder: "One link per line\nBilibili / YouTube / Douyin",
    urlHint: "One link per line. Duplicates are removed automatically.",
    urlsParsed: "Found {n} links",
    urlsInvalid: "{n} lines could not be parsed",
    sessionidLabel: "Login cookies (optional)",
    sessionidPlaceholder: "Paste Netscape cookies.txt (best for batches), or sessionid=… for a single platform",
    cookiesOk: "Login cookies look usable.",
    cookiesNeed: "Login cookies required — paste above, then submit.",
    cookiesHint: "Saved locally as cookies.txt for downloads only. One paste applies to the whole batch.",
    cookiesPlatformTitle: "By platform",
    cookiesPlatformRequired: "{platform} · {n} links · login required · missing",
    cookiesPlatformOptional: "{platform} · {n} links · no login needed",
    cookiesPlatformSoft: "{platform} · {n} links · usually no login · add cookies if download fails",
    cookiesPlatformReady: "{platform} · {n} links · ready",
    cookiesBlockBatch: "This batch needs login cookies for: {platforms}",
    cookiesLocalDetected: "Local cookies.txt detected on this machine.",
    batchQueued: "{n} items queued — dual-lane will fill free slots.",
    viewTabsLabel: "Workbench views",
    viewNew: "New task",
    viewActive: "Running",
    viewActiveEmpty: "No tasks are running right now. Submit a new task to get started.",
    viewDone: "Completed",
    viewDoneEmpty: "Nothing here yet. Finished and failed jobs will show up here.",
    batchJobsTitle: "Batch jobs",
    currentJobsTitle: "Current tasks",
    batchSummary: "{total} packs · {running} running · {queued} queued",
    historyTitle: "Task history",
    historyEmpty: "No jobs yet. Submit one above to see its status and progress here.",
    historyRefresh: "Refresh",
    historyRefreshing: "Refreshing…",
    historyManualTag: "CLI",
    historyUpdatedAgo: "updated {n}s ago",
    historyGroupTag: "Collection",
    historyGroupCount: "{n} jobs",
    progressNow: "Now: {stage}",
    progressEta: "ETA {time}",
    etaSeconds: "{n}s",
    etaMinutes: "{n} min",
    etaHours: "{n} h",
    expand: "Expand",
    collapse: "Collapse",
    detailTitle: "Job details",
    detailLoading: "Loading details…",
    detailEmpty: "No sub-tasks for this job.",
    jobCancel: "Cancel pack",
    jobRetry: "Retry",
    jobDelete: "Delete",
    jobDeleteConfirm: "Delete {n} finished task(s) for “{name}”? Only the queue record is removed; files and notes are kept.",
    openFile: "Open file",
    openFolder: "Open folder",
    queuePause: "Pause queue",
    queueResume: "Resume queue",
    queuePaused: "Queue paused — running jobs finish, then no new jobs start.",
    modulesSection: "Workflows",
    moduleTranslate: "Subtitles",
    moduleNotes: "Notes",
    moduleClips: "Clips",
    modulesHint: "Toggle which workflows run on this batch.",
    sourceSection: "Sources",
    langsSection: "Languages",
    clipsSection: "Clips per item",
    langsHint: "Pick target languages for captions and notes. The spoken source language is always kept even if unchecked here.",
    langsSelectAll: "Select all",
    langsClear: "Clear",
    langsNeedOne: "Select at least one language.",
    langsPick: "Choose languages",
    langsDone: "Done",
    langsSearch: "Search languages",
    langsEmpty: "No matching language",
    langsAllLabel: "All languages",
    intentFull: "This run: full pipeline (download → notes).",
    intentPost: "This run: re-translate {n} languages (reuse transcription).",
    intentClips: "This run: re-cut MP4 only (no ASR).",
    intentMedia: "This run: refresh GIF / MP4 only (no ASR).",
    intentPostproc: "This run: enhance / compress / concat / publish only (no ASR; remix entry gated).",
    intentNoop: "Already done — nothing to change. Open notes below.",
    intentCached: "Notes already exist for this link.",
    mediaSection: "Clips per item",
    fileLabel: "Video files",
    submit: "Start workflow",
    reset: "Reset",
    submitting: "Queued…",
    processing: "Processing…",
    busy: "Lane slots are full right now. Yours is queued — content∥media will start when a slot frees.",
    queueAhead: "Running now: {title} · {stage} {percent}%",
    queuePosition: "Your job is #{n} in line — starts when a dual-lane slot frees.",
    statusPending: "Queued",
    statusProcessing: "Processing",
    statusDone: "Done",
    statusPublished: "Published",
    statusPartial: "Partial",
    statusFailed: "Failed",
    statusCancelled: "Cancelled",
    stepLangChips: "Languages",
    stepRetry: "Retry language",
    stepsSummary: "{done}/{total} languages",
    waitingDeps: "Waiting on {dep} before this job can start.",
    laneFull: "Your lane is full — starts when a slot frees.",
    openNotes: "Open notes",
    hint: "We publish written notes and short clips only — not the full original video.",
    apiDown: "Backend offline. Start subtitle_pipeline with yarn api on port 8901.",
    progressActive: "Running",
    progressStale: "No updates for 5+ minutes — may be stuck",
    stageQueued: "Waiting to start",
    stageDownload: "Downloading audio/video",
    stageTranscribe: "Transcribing speech",
    stageTranslate: "Translating subtitles",
    stageNotes: "Writing notes",
    stageLocalize: "Localizing notes",
    stageGif: "Extracting step GIFs",
    stageExport: "Publishing to site",
    stageDone: "Complete",
    stageFailed: "Failed",
    stageCancelled: "Cancelled",
    progressLangs: "{n}/{total} languages",
    alreadyDone: "Notes already exist for this video.",
    framesBlockTitle: "GIF / stills",
    framesLabel: "Step images (GIF / still)",
    framesAuto: "Auto (recommend)",
    framesNone: "No images",
    framesGif: "GIF only",
    framesJpg: "Still only",
    gifRangesLabel: "GIF / still ranges (start → end)",
    gifSecLabel: "GIF length in seconds (1–20)",
    videoDurationHint: "Video length ≈ {n}s — start/end cannot exceed this.",
    framesHint:
      "Same as MP4: fill start/end seconds, add more rows if needed. Each row cuts one GIF/still. Leave empty with Auto to follow subtitle steps (default 4s).",
    gifAdd: "Add GIF range",
    gifTooLong: "Each GIF/still range can be at most {n}s long.",
    clipsBlockTitle: "MP4 clips",
    clipsLabel: "MP4 ranges (start → end)",
    clipsStart: "Start time (s)",
    clipsEnd: "End time (s)",
    clipsAdd: "Add range",
    clipsRemove: "Remove",
    clipsHint:
      "Cuts short MP4 from start→end. Finished job + unchanged languages + “No images” → re-cut MP4 only. Change the language list to re-translate.",
    clipsNeedBoth: "Fill both start and end for each range.",
    clipsEndAfterStart: "End must be greater than start.",
    clipsOverDuration: "Start/end cannot exceed video length ({n}s).",
    clipsInvalidNumber: "Enter a valid time in seconds.",
    clipsTooLong: "Each MP4 range can be at most {n}s long.",
    linkMediaTitle: "Items in this batch",
    linkMediaOverride: "Custom GIF/MP4 for this item",
    linkMediaExpand: "Edit clips",
    linkMediaCollapse: "Hide",
    linkMediaUseGlobal: "Uses defaults above",
    filesHint: "Each file gets its own GIF/MP4 card in step 2.",
    filesParsed: "{n} files selected",
    filesNeedOne: "Select at least one file.",
    filesDropTitle: "Drop videos here",
    filesDropBrowse: "or browse files",
    filesDropTypes: "mp4 · mov · mkv · webm · m4a · wav",
    filesClear: "Clear all",
    defaultsTitle: "Shared defaults",
    applyDefaultsAll: "Sync first item → all",
    workflowMediaHint: "Each item has its own GIF / MP4 ranges.",
    workflowMediaEmpty: "Add a link or file above — a clip card appears for each item.",
    workflowRailSource: "Source",
    workflowRailTranslate: "Translate",
    workflowRailNotes: "Notes",
    workflowRailClips: "Clips",
    workflowRailDehardsub: "Unburn captions",
    workflowRailDeblur: "Deblur",
    workflowRailEnhance: "Enhance",
    workflowRailCompress: "Compress",
    workflowRailConcat: "Concat",
    workflowRailRemix: "Remix",
    workflowRailRemixSoon: "Redesign · edit / dub / cast swap",
    workflowRailPublish: "Publish",
    workflowRailLangs: "Languages",
    workflowRailSoon: "Soon",
    workflowRailHint:
      "Two lanes: content (translate/notes) can run beside media (unburn → clips∥post).",
    workflowRailContentLane: "Content",
    workflowRailMediaLane: "Media",
    inputFromLabel: "Input from",
    inputFromAuto: "Auto (previous step)",
    inputFromSource: "Source video",
    enhanceSection: "Enhance",
    enhanceHint: "Sharpen the working video (concat if you made one, otherwise the source). No AI upscaler in this version.",
    enhanceStrength: "Strength",
    enhanceLight: "Light",
    enhanceMedium: "Medium",
    enhanceStrong: "Strong (1.5× then cap)",
    compressSection: "Compress",
    compressHint: "Re-encode with H.264 for a smaller file. Runs after concat/enhance (remix/remake entry gated).",
    compressHeight: "Max height",
    compressKeep: "Keep size",
    compressCrf: "Quality (CRF, lower = larger)",
    concatHint: "Joins this item’s MP4 ranges in order. Need at least two ranges.",
    concatNeedTwo: "Concat needs at least two MP4 ranges on each item.",
    remixSection: "Vertical pack",
    remixHint:
      "Entry gated (AI remake redesign). Was: 9:16 cut with notes one-liner overlay; captions not burned in; no TTS.",
    derivedTitle: "Processed video",
    packZipDownload: "Download Job Pack (.zip)",
    packageSection: "Package",
    packageCourse: "Course pack",
    packageCourseHint: "Subtitles + structured notes (20 langs)",
    packageRemix: "Remix pack",
    packageRemixHint: "Paused on workbench — see AI remake design doc",
    packageAdvanced: "Advanced",
    packageAdvancedHint: "Pick every workflow yourself",
    packageDailyHint: "Daily site feed uses Discover + batch — not this form.",
    packageShowAdvanced: "Show all workflows",
    kpFillFromNotes: "Fill clips from notes",
    kpFillBusy: "Matching…",
    kpFillNeedJob: "Finish notes on a job first, then fill clip ranges.",
    kpFillFailed: "Could not map notes to clip ranges.",
    kpFillEmpty: "No key-point time ranges found.",
    derivedEnhance: "Download enhanced MP4",
    derivedCompress: "Download compressed MP4",
    derivedConcat: "Download concatenated MP4",
    derivedRemix: "Download 9:16 vertical-pack MP4",
    derivedRemixVtt: "Download overlay captions (.vtt)",
    stageEnhance: "Enhancing video",
    stageCompress: "Compressing video",
    stageConcat: "Concatenating clips",
    stageRemix: "Vertical pack",
    stagePublish: "Publishing",
    accountsSection: "Publish accounts",
    accountsHint:
      "Separate from download cookies. Stored only on this machine; never exported to the site.",
    accountBind: "Bind",
    accountUnbind: "Unbind",
    accountValid: "Valid",
    accountInvalid: "Invalid",
    accountUnbound: "Not bound",
    accountSecret: "Creator cookies / session",
    accountLabel: "Label",
    accountId: "Account id",
    accountDouyin: "Douyin",
    accountKuaishou: "Kuaishou",
    accountNeedBind: "Bind at least one valid Douyin or Kuaishou account before publishing.",
    publishSection: "Publish",
    publishHint:
      "Writes a per-platform ledger from the working video (vertical-pack entry gated). v1 stages files locally — Douyin/Kuaishou have no official third-party upload API.",
    derivedPublish: "Download publish report",
  },
  ask: {
    lede: "Ask questions about the project knowledge base. Answers are grounded in indexed docs with sources cited.",
    placeholder: "Ask anything, e.g. Which workspace packs are available and how much do they cost?",
  },
  hub: {
    kicker: "Materials",
    headline: "Materials hub",
    lede: "Browse pipeline outputs — videos (incl. muted), audio tracks, captions, notes — in one catalog.",
    searchPh: "Search name, tags, or what’s in the frame…",
    all: "All",
    kindImages: "Images",
    kindVideos: "Videos",
    kindDocs: "Docs",
    kindAudio: "Audio tracks",
    fSilent: "Silent",
    fGif: "GIFs",
    fRaw: "Camera RAW",
    fSubs: "Captions",
    fTranslate: "Translations",
    fPdf: "PDF",
    fDoc: "Word docs",
    fText: "Notes",
    fSheet: "Spreadsheets",
    fSlide: "Slides",
    fData: "Data/Code",
    kindProject: "Projects",
    kindVector: "Vectors",
    kindModel3d: "3D",
    kindFont: "Fonts",
    kindOther: "Other",
    formFilter: "Content form",
    topicFilter: "Topic",
    usageFilter: "Usage",
    formAll: "All forms",
    formUnclassified: "Unclassified",
    uploadForm: "Form",
    uploadTopics: "Topics",
    uploadUsage: "Usage",
    upload: "Upload",
    refresh: "Refresh",
    openCrop: "Open crop workbench",
    openAgent: "AI Agent",
    agentHeadline: "Materials AI Agent",
    agentLede: "Dedicated agent workspace: search, job checkup, near-dupes, missing covers, shots. Attach images/videos to ingest then image-search or master analysis.",
    agentPh: "Message the agent… or drop an image/video here",
    agentSend: "Send",
    agentStop: "Stop",
    agentNew: "New chat",
    agentBack: "Back to catalog",
    agentRunning: "Agent is working…",
    agentEmpty: "What should we do with the materials library?",
    agentNoModel: "No local chat model. Run: ollama pull qwen2.5:7b",
    agentHint: "Enter send · Shift+Enter newline · attach image/video",
    agentAttach: "Attach media",
    agentAttachHint: "Attach an image for similar-frame search, or a video for master/shot checkup (Skill D / E).",
    agentAttachFail: "Upload failed",
    agentUploadRejected: "Executables/scripts cannot be attached as materials",
    agentUploading: "Uploading…",
    agentDefaultImgAsk: "Search the library for similar frames to this image",
    agentDefaultVidAsk: "Analyze this uploaded video (master / shots / missing cover)",
    agentSugCover: "Missing covers",
    agentSugDupes: "Near-dupes",
    agentSugMaintain: "Health check",
    agentSugSegment: "Find shots",
    agentSugCoverTask: "List materials missing covers, silent first",
    agentSugDupesTask: "Report near-duplicate clusters in the library",
    agentSugMaintainTask: "Run maintain health check and summarize broken or incomplete assets",
    agentSugSegmentTask: "Find masters with role:master, then get_shots for a useful segment timeline — do not invent clip files",
    agentOnline: "Model ready",
    agentOffline: "Model offline",
    agentChats: "History",
    agentUntitled: "New chat",
    agentDeleteThread: "Delete conversation",
    empty: "No matching materials",
    emptyHint: "Finish a try job, or upload files here.",
    loading: "Loading…",
    statTotal: "Items",
    tags: "Tags",
    mediaType: "Media type",
    uploadDefaults: "Upload defaults",
    uploadDefaultsHint: "Applies to files you upload from now on — not a filter for the list below.",
    formPickSearch: "Search form / topic / usage…",
    formPickEmpty: "No match",
    filterSearch: "Search",
    filterSort: "Sort",
    sysTags: "System tags",
    clear: "Clear filters",
    save: "Save",
    close: "Close",
    del: "Delete",
    favorite: "Favorite",
    unfavorite: "Unfavorite",
    favOnly: "Favorites only",
    select: "Select",
    selCount: "{n} selected",
    selectAll: "Select page",
    clearSel: "Clear",
    favMany: "Favorite selected",
    delMany: "Delete selected",
    deletedMany: "Deleted {n}",
    dropUpload: "Drop files here to upload",
    batch: "Batch manage",
    selHint: "Select items to manage",
    copyPath: "Copy path",
    openFile: "Open file",
    typeSize: "Type · size",
    path: "Path",
    missing: "File missing",
    prev: "Prev",
    next: "Next",
    pageOf: "{p} of {t} loaded",
    loadMore: "Load more",
    modeAuto: "Search: auto",
    modeLex: "Search: lexical",
    modeSem: "Search: semantic",
    sortDefault: "Relevance",
    sortNewest: "Newest",
    sortName: "Name",
    sortSize: "Size",
    hitOf: "“{q}” · {n}",
    saved: "Saved",
    deleted: "Deleted",
    uploadSummary: "Added {a}, duplicates {d}, failed {f}",
    asideFilter: "Filters",
    asideCollapse: "Collapse filters",
    asideExpand: "Expand filters",
    more: "More",
    searchMode: "Search mode",
    gridAuto: "Auto columns",
    gridTwo: "2 columns",
    gridOne: "1 column",
    uploading: "Uploading {name} {pct}%",
    pendingBadge: "Processing",
    tooLarge: "File too large (max 2 GB) — use link ingest or CLI",
    error: "Materials API unavailable",
    backendHint: "Start hub API: pm2 start ecosystem.config.cjs --only vitual-hub-api",
    hitReason: "Why it matched",
    hitBadgeSpeech: "Speech",
    hitBadgeFrame: "Frame",
    hitBadgeSim: "Similar frame",
    hitShot: "shot",
    zoomTitle: "Click to enlarge",
    img1to1: "1:1 original size — scroll to view",
    imgFit: "Fit to window · click image for 1:1",
    missingStep: "Missing step",
    reviewedYes: "Reviewed",
    reviewedNo: "Not reviewed",
    readyYes: "Ready",
    readyNo: "Not ready",
    readyReason: "Ready because",
    exportTitle: "Export",
    exportPickLang: "Subtitle language",
    bulkExport: "Export",
    bulkExportHint: "Deliver the selected items: choose a subtitle language, preview, then confirm.",
    exportOnlySource: "Source only (no subtitle)",
    exportPlan: "Preview plan",
    exportConfirm: "Confirm export",
    exportDownload: "Download",
    exportResult: "Result",
    subsTitle: "Subtitle preview",
    subsLang: "Language",
    subsCues: "cues",
    subsDuration: "Duration",
    subsFilter: "Search subtitle text…",
    subsCopyText: "Copy text",
    subsDownload: "Download subtitle",
    subsLinkedVideo: "Linked video",
    subsSeekHint: "Click a line to seek the linked video",
    subsLoadErr: "Failed to load subtitle",
    copied: "Copied",
    pvTitle: "Content preview",
    pvLoading: "Reading preview…",
    pvError: "Could not read this file",
    pvEmpty: "File is empty",
    pvEncoding: "Encoding",
    pvChars: "chars",
    pvLines: "lines",
    pvWrap: "Wrap lines",
    pvMore: "Load more text",
    pvTruncated: "Showing the first {n} characters",
    pvTableHint: "First {r} rows × {c} columns",
    pvHexTitle: "File header (hex)",
    pvPdfFallback: "If the PDF does not appear above, open it in a new tab",
    pvFontSample: "Font specimen",
    pvMediaErr: "This browser cannot decode the file",
    pvOpenHint: "Open it with the matching desktop app, or use “Open file” below.",
    pvReasonSvg: "SVG is rendered as a static image; scripts never run.",
    pvReasonImage: "RAW / HEIC / TIFF cannot be displayed by browsers. Generate a thumbnail or use a photo app.",
    pvReasonMedia: "This container or codec may not play in browsers. Transcode to MP4 (H.264) / WebM or MP3 / WAV.",
    pvReasonOffice: "Extracted text and cells only — original layout is not preserved.",
    pvReasonLegacyOffice: "Legacy binary Office files cannot be parsed here. Re-save as .docx / .xlsx / .pptx.",
    pvReasonRtf: "RTF is shown as approximate plain text; formatting is dropped.",
    pvReasonActive: "Potentially active content: source text only, nothing is executed.",
    pvReasonSniffed: "Unknown extension; preview based on content sniffing.",
    pvReasonNoRenderer: "No browser renderer for this format; the file header is shown below.",
    pvReasonParseErr: "Preview parsing failed; showing the file header instead.",
    collMode: "Collections",
    collModeHint: "Browse as collections, ungrouped items, or a flat list",
    collFlat: "All",
    collSection: "Collections",
    collLooseSection: "Ungrouped",
    collEmpty: "No collections in the current results",
    collLooseEmpty: "No ungrouped items in the current results",
    collTitle: "Video set",
    collCount: "{n} items",
    collExpand: "Expand",
    collCollapse: "Collapse",
    collFilterJob: "Only this set",
    collSelectAll: "Select set",
    collDeselectAll: "Deselect set",
    collSubsPack: "Subtitles / translations",
    collAlbumTitle: "Album",
    addToAlbum: "Add to album",
    addToAlbumHint: "Add to a video set (job) or your album — or create an album below",
    albumNew: "New album",
    albumNamePh: "Album name",
    albumCreate: "Create & add",
    albumAdded: "Added to album",
    albumEmpty: "No albums yet — create one below",
    albumMine: "My albums",
    albumRename: "Rename",
    albumRenamePh: "New album name",
    albumRenamed: "Album renamed",
    albumDelete: "Delete album",
    albumDeleteConfirm: "Dissolve album “{name}”? Files stay; only the grouping is removed.",
    albumDeleted: "Album dissolved",
    jobDissolve: "Dissolve set",
    jobDissolveConfirm: "Dissolve video set “{name}”? Files stay; job: tags are cleared from members.",
    leaveColl: "Remove from set",
    leaveCollHint: "Pick the set to remove the selected items from",
    leaveCollEmpty: "The selected items are not in any set",
    leaveCollConfirm: "Remove {n} item(s) from “{name}”?",
    leftColl: "Removed from set",
    collManage: "Manage",
    moveMany: "Move",
    moveManyHint: "Set content form for selected items",
    moveForm: "Content form",
    movedMany: "Moved {n}",
    bulkWorking: "Working…",
    exitSelect: "Done",
  },
};

const zh: UiCopy = {
  feed: {
    kicker: "已发布",
    headline: "视频笔记列表",
    lede: "浏览已完成转写、翻译并导出的视频笔记。",
    cta: "查看笔记",
    empty: "还没有已发布的笔记。请先在首页处理一条视频。",
    searchPlaceholder: "搜索标题、主题或要点…",
    colTitle: "标题",
    colPlatform: "平台",
    colTopic: "主题",
    colHighlights: "要点预览",
    colPoints: "条数",
    colAction: "操作",
    pagePrev: "上一页",
    pageNext: "下一页",
    pageStatus: "第 {from}–{to} 条，共 {total} 条",
    perPage: "每页",
    noResults: "没有匹配的笔记。",
  },
  article: {
    notes: "总结",
    overview: "总体总结",
    openNotes: "查看笔记",
    closeNotes: "关闭",
    focuses: "重点",
    keyPoints: "要点",
    hardPoints: "难点",
    source: "来源",
    feed: "列表",
    captions: "逐句字幕",
    downloadCaptions: "下载字幕（.srt）",
    downloadNotes: "下载笔记",
    downloadClips: "下载 MP4 片段",
    downloadClipItem: "片段",
    downloadClipFile: "下载",
    previewClip: "预览",
    viewFrame: "点击查看",
    mediaPreview: "画面",
    mediaOpen: "查看画面",
    mediaGifKind: "动图",
    mediaTabClip: "MP4",
    mediaBack: "返回列表",
    mediaCount: "{n} 项",
    clipsEmpty:
      "还没有 MP4 片段。请在首页「② MP4 片段」填写开始/结束秒（例如 10→20），再点生成。上方「① GIF 时长」不会出现在这里。",
    segmentCaptions: "该片段对应字幕",
    downloadSegmentCaptions: "下载片段字幕（.srt）",
    disclaimer: "本站只整理文字步骤与短片段，不托管完整原视频。完整演示请到原平台。",
    watchYoutube: "去 YouTube 观看",
    watchBilibili: "去 B 站观看",
    watchDouyin: "去抖音观看",
    unlock: "看一段广告，解锁完整笔记",
    unlocking: "广告播放中",
    lockedHint: "重点和难点在广告后开放。",
    morePoints: "还有 {n} 条",
    remixPlay: "9:16 竖屏包装（字幕叠在画面上，不烧进视频）",
    dehardsubPlay: "去烧录字幕版（干净画面）",
  },
  nav: {
    language: "语言",
    brand: "Vitual",
    workbench: "裁剪",
    feed: "列表",
    ask: "问问一桌",
    hub: "素材中心",
    crawler: "素材采集",
    menu: "菜单",
    themeLight: "浅色",
    themeDark: "深色",
    themeToLight: "切换到浅色",
    themeToDark: "切换到深色",
  },
  try: {
    kicker: "批量工作流",
    headline: "添加链接或文件，再逐条设置裁剪",
    lede: "可一次粘贴多条链接，或上传多个视频。每条各自配置 GIF/MP4 区间，再生成多语言笔记与字幕。支持 B 站、YouTube、抖音及本机 mp4/mov。",
    tabUrl: "粘贴链接",
    tabUpload: "上传文件",
    urlLabel: "视频链接",
    urlPlaceholder: "一行一个链接\nB 站 / YouTube / 抖音",
    urlHint: "一行一条链接，重复会自动去重。",
    urlsParsed: "已识别 {n} 条链接",
    urlsInvalid: "{n} 行无法解析",
    sessionidLabel: "登录态（可选）",
    sessionidPlaceholder: "批量推荐粘贴 Netscape cookies.txt 全文；或 sessionid=…（单平台）",
    cookiesOk: "登录态可用。",
    cookiesNeed: "需要登录态 — 请粘贴后提交。",
    cookiesHint: "仅写入本机 cookies.txt 用于下载，整批任务共用同一份登录态。",
    cookiesPlatformTitle: "按平台",
    cookiesPlatformRequired: "{platform} · {n} 条 · 需要登录 · 未提供",
    cookiesPlatformOptional: "{platform} · {n} 条 · 无需登录",
    cookiesPlatformSoft: "{platform} · {n} 条 · 通常无需登录 · 下载失败时可补 cookie",
    cookiesPlatformReady: "{platform} · {n} 条 · 已就绪",
    cookiesBlockBatch: "本批需要以下平台的登录态：{platforms}",
    cookiesLocalDetected: "已检测到本机 cookies.txt。",
    batchQueued: "已排队 {n} 条 — 双轨有空位会并行开跑。",
    viewTabsLabel: "工作台视图",
    viewNew: "新任务",
    viewActive: "进行中",
    viewActiveEmpty: "当前没有进行中的任务。在「新任务」提交后即可在这里跟踪进度。",
    viewDone: "已完成",
    viewDoneEmpty: "这里还没有记录。已完成或失败的任务会显示在这里。",
    batchJobsTitle: "批量任务",
    currentJobsTitle: "当前任务",
    batchSummary: "共 {total} 个合集 · {running} 进行中 · {queued} 排队",
    historyTitle: "任务历史",
    historyEmpty: "暂无任务。在上方提交后，这里会显示状态与进度。",
    historyRefresh: "刷新",
    historyRefreshing: "刷新中…",
    historyManualTag: "命令行",
    historyUpdatedAgo: "{n} 秒前更新",
    historyGroupTag: "合集",
    historyGroupCount: "{n} 项任务",
    progressNow: "当前：{stage}",
    progressEta: "约剩余 {time}",
    etaSeconds: "{n} 秒",
    etaMinutes: "{n} 分钟",
    etaHours: "{n} 小时",
    expand: "展开详情",
    collapse: "收起详情",
    detailTitle: "任务详情",
    detailLoading: "正在加载详情…",
    detailEmpty: "该任务没有子任务。",
    jobCancel: "取消整包",
    jobRetry: "重跑",
    jobDelete: "删除",
    jobDeleteConfirm: "删除「{name}」下的 {n} 条已完成任务？只移除队列记录，文件和笔记保留。",
    openFile: "打开文件",
    openFolder: "打开所在文件夹",
    queuePause: "暂停队列",
    queueResume: "继续队列",
    queuePaused: "队列已暂停 — 进行中的任务跑完后不再启动新任务。",
    modulesSection: "本次工作流",
    moduleTranslate: "字幕翻译",
    moduleNotes: "结构化笔记",
    moduleClips: "切片",
    modulesHint: "点顶部开关选择本轮工作流；灰色为未上线。",
    sourceSection: "来源",
    langsSection: "翻译语言",
    langsHint: "勾选字幕/笔记目标语。口播源语言会自动保留，即使这里没勾也保留源字幕与源笔记。",
    langsSelectAll: "全选",
    langsClear: "清空",
    langsNeedOne: "请至少选择一种语言。",
    langsPick: "选择语言",
    langsDone: "完成",
    langsSearch: "搜索语言",
    langsEmpty: "无匹配语言",
    langsAllLabel: "全部语言",
    intentFull: "本次：全量处理（下载 → 笔记）。",
    intentPost: "本次：重翻 {n} 种语言（复用转写，不重跑 Whisper）。",
    intentClips: "本次：只重切 MP4（不跑转写）。",
    intentMedia: "本次：只刷新 GIF / MP4（不跑转写）。",
    intentPostproc: "本次：只跑增强 / 压缩 / 拼接 / 发布（不跑转写；二创入口暂关）。",
    intentNoop: "已完成且无变更 — 可直接查看笔记。",
    intentCached: "该链接已生成过笔记。",
    mediaSection: "逐条裁剪",
    fileLabel: "视频文件",
    submit: "开始工作流",
    reset: "重置",
    submitting: "提交中…",
    processing: "处理中…",
    busy: "当前双轨槽位已满，你的任务已排队，有空位会自动开跑。",
    queueAhead: "前方正在处理：{title} · {stage} {percent}%",
    queuePosition: "你的任务排在第 {n} 位，双轨有空位时会自动开始。",
    statusPending: "排队中",
    statusProcessing: "处理中",
    statusDone: "完成",
    statusPublished: "已发布",
    statusPartial: "部分完成",
    statusFailed: "失败",
    statusCancelled: "已取消",
    stepLangChips: "语言",
    stepRetry: "重试该语",
    stepsSummary: "语言 {done}/{total}",
    waitingDeps: "等待依赖 {dep} 就绪后才会开始。",
    laneFull: "本轨槽位已满，有空位会自动开跑。",
    openNotes: "查看笔记",
    hint: "本站只整理文字步骤与短片段，不托管完整原视频。",
    apiDown: "后台未启动。请在 subtitle_pipeline 目录运行 yarn api（8901 端口）。",
    progressActive: "运行中",
    progressStale: "超过 5 分钟无更新，可能已卡住",
    stageQueued: "排队等待",
    stageDownload: "下载音视频",
    stageTranscribe: "语音转写",
    stageTranslate: "翻译字幕",
    stageNotes: "生成笔记",
    stageLocalize: "多语言笔记",
    stageGif: "截取步骤 GIF",
    stageExport: "导出到站点",
    stageDone: "已完成",
    stageFailed: "失败",
    stageCancelled: "已取消",
    progressLangs: "{n}/{total} 种语言",
    alreadyDone: "该视频已生成过笔记，可直接查看。",
    framesBlockTitle: "GIF / 静帧",
    framesLabel: "步骤配图（GIF / 静帧）",
    framesAuto: "自动（推荐）",
    framesNone: "不要图",
    framesGif: "只要 GIF",
    framesJpg: "只要静帧",
    gifRangesLabel: "按秒数截取 GIF / 静帧",
    gifSecLabel: "GIF 时长（秒，1–20）",
    videoDurationHint: "视频约 {n} 秒 — 开始/结束都不能超过总长。",
    framesHint:
      "与下方 MP4 一样：填开始/结束秒，可「加一段」。每行切一张 GIF/静帧。自动模式下不填则仍按字幕要点切（默认 4 秒）。",
    gifAdd: "加一段 GIF",
    gifTooLong: "单段 GIF/静帧最长 {n} 秒，请缩短区间。",
    clipsBlockTitle: "MP4 片段",
    clipsLabel: "按秒数截取 MP4",
    clipsStart: "开始时间（秒）",
    clipsEnd: "结束时间（秒）",
    clipsAdd: "加一段",
    clipsRemove: "删除",
    clipsHint:
      "按「开始→结束」切短 MP4。已完成且语言未改：选「不要图」+ 填区间 → 只重切。改语言列表 → 重翻（复用转写）。",
    clipsNeedBoth: "每一段的开始、结束都要填。",
    clipsEndAfterStart: "结束时间必须大于开始时间。",
    clipsOverDuration: "开始/结束不能超过视频总长（{n} 秒）。",
    clipsInvalidNumber: "请填写有效的秒数。",
    clipsTooLong: "单段 MP4 最长 {n} 秒，请缩短区间。",
    linkMediaTitle: "本批条目",
    linkMediaOverride: "本条使用独立 GIF/MP4 设置",
    linkMediaExpand: "编辑裁剪",
    linkMediaCollapse: "收起",
    linkMediaUseGlobal: "使用上方默认设置",
    filesHint: "每个文件会在步骤「逐条裁剪」里出现独立卡片。",
    filesParsed: "已选 {n} 个文件",
    filesNeedOne: "请至少选择一个文件。",
    filesDropTitle: "把视频拖到这里",
    filesDropBrowse: "或点击选择文件",
    filesDropTypes: "mp4 · mov · mkv · webm · m4a · wav",
    filesClear: "清空",
    defaultsTitle: "共用默认",
    applyDefaultsAll: "将第一条同步到全部",
    workflowMediaHint: "每条链接或每个文件各自配置 GIF 与 MP4。",
    workflowMediaEmpty: "先在上方添加链接或文件，每条会出现一张裁剪卡片。",
    clipsSection: "逐条裁剪",
    workflowRailSource: "来源",
    workflowRailTranslate: "翻译",
    workflowRailNotes: "笔记",
    workflowRailClips: "切片",
    workflowRailDehardsub: "去烧录字幕",
    workflowRailDeblur: "去模糊",
    workflowRailEnhance: "增强",
    workflowRailCompress: "压缩",
    workflowRailConcat: "拼接",
    workflowRailRemix: "二创",
    workflowRailRemixSoon: "待重立 · 剪辑/配音/换人",
    workflowRailPublish: "发布",
    workflowRailLangs: "语言",
    workflowRailSoon: "待上线",
    workflowRailHint:
      "双轨：内容轨（翻译/笔记）可与媒体轨（去烧录 → 切片∥后处理）并行。",
    workflowRailContentLane: "内容轨",
    workflowRailMediaLane: "媒体轨",
    inputFromLabel: "输入来自",
    inputFromAuto: "自动（上一步产物）",
    inputFromSource: "源片",
    enhanceSection: "画质增强",
    enhanceHint: "锐化当前工作视频（有拼接则用拼接结果，否则用源片）。本版不用 AI 超分。",
    enhanceStrength: "强度",
    enhanceLight: "轻",
    enhanceMedium: "中",
    enhanceStrong: "强（先放大再限高）",
    compressSection: "缩小体积",
    compressHint: "H.264 重编码压体积，接在增强或拼接之后（竖屏包装/AI 二创入口暂关）。",
    compressHeight: "高度上限",
    compressKeep: "保持原分辨率",
    compressCrf: "质量 CRF（越小越大）",
    concatHint: "按顺序拼接本条的 MP4 区间，至少两段。",
    concatNeedTwo: "拼接需要每条至少两段 MP4 区间。",
    remixSection: "竖屏包装",
    remixHint:
      "入口暂关（待 AI 二创重立）。原能力：9:16 成片，片头叠笔记一句话，字幕外挂不烧录，不做配音。",
    derivedTitle: "处理后的视频",
    packZipDownload: "下载 Job Pack（.zip）",
    packageSection: "套餐",
    packageCourse: "跟课包",
    packageCourseHint: "20 语字幕 + 结构化笔记",
    packageRemix: "二创包",
    packageRemixHint: "工作台已置灰；口径见 AI 二创设计文档",
    packageAdvanced: "高级",
    packageAdvancedHint: "自行勾选每一个工作流",
    packageDailyHint: "日更站走发现 + batch，不在本表单。",
    packageShowAdvanced: "显示全部工作流",
    kpFillFromNotes: "从笔记要点填区间",
    kpFillBusy: "对齐中…",
    kpFillNeedJob: "请先跑完笔记任务，再一键填切片。",
    kpFillFailed: "无法把要点对齐到时间轴。",
    kpFillEmpty: "没有可用的要点时间区间。",
    derivedEnhance: "下载增强版 MP4",
    derivedCompress: "下载压缩版 MP4",
    derivedConcat: "下载拼接 MP4",
    derivedRemix: "下载 9:16 竖屏包装 MP4",
    derivedRemixVtt: "下载叠加字幕（.vtt）",
    stageEnhance: "画质增强",
    stageCompress: "压缩体积",
    stageConcat: "拼接片段",
    stageRemix: "竖屏包装",
    stagePublish: "发布台账",
    accountsSection: "发布账号",
    accountsHint: "与下载 cookies 分开。只存在本机，不会进站点导出。",
    accountBind: "绑定",
    accountUnbind: "解绑",
    accountValid: "有效",
    accountInvalid: "失效",
    accountUnbound: "未绑定",
    accountSecret: "创作者 cookies / 登录态",
    accountLabel: "备注名",
    accountId: "账号 id",
    accountDouyin: "抖音",
    accountKuaishou: "快手",
    accountNeedBind: "发布前请先绑定至少一个有效的抖音或快手账号。",
    publishSection: "一键发布",
    publishHint:
      "把当前工作视频写入已绑定且有效的平台台账（竖屏包装入口暂关）。v1 只做本机分发记录，不向抖音/快手服务器投稿（没有官方第三方上传接口）。",
    derivedPublish: "下载发布报告",
  },
  ask: {
    lede: "基于项目知识库（Milvus 向量库 + 本地大模型）回答问题，答案附引用来源。",
    placeholder: "向知识库提问，例如：有哪些职场资产包？分别多少钱？",
  },
  hub: {
    kicker: "素材",
    headline: "素材中心",
    lede: "流水线产物与上传文件统一编目：有声视频、无声画面、音轨、字幕、笔记。",
    searchPh: "搜索文件名、标签，或画面里的东西…",
    all: "全部",
    kindImages: "图片",
    kindVideos: "视频",
    kindDocs: "文档",
    kindAudio: "音轨",
    fSilent: "静音",
    fGif: "动图",
    fRaw: "相机原片",
    fSubs: "字幕",
    fTranslate: "翻译",
    fPdf: "PDF",
    fDoc: "文稿",
    fText: "笔记",
    fSheet: "表格",
    fSlide: "演示",
    fData: "数据/代码",
    kindProject: "工程",
    kindVector: "矢量",
    kindModel3d: "三维",
    kindFont: "字体",
    kindOther: "其他",
    formFilter: "内容形式",
    topicFilter: "题材",
    usageFilter: "用途",
    formAll: "全部形式",
    formUnclassified: "未归类",
    uploadForm: "内容形式",
    uploadTopics: "题材",
    uploadUsage: "用途",
    upload: "上传",
    refresh: "刷新",
    openCrop: "打开裁剪工作台",
    openAgent: "AI Agent",
    agentHeadline: "素材 AI Agent",
    agentLede: "独立 Agent 工作台：检索、job 体检、近重复、缺封面、镜头。可上传图片/视频入库，再以图搜图或按母版方案 A 分析。",
    agentPh: "给 Agent 发消息… 也可拖入图片/视频",
    agentSend: "发送",
    agentStop: "停止",
    agentNew: "新对话",
    agentBack: "返回素材目录",
    agentRunning: "Agent 执行中…",
    agentEmpty: "想让我对素材库做什么？",
    agentNoModel: "未检测到本地对话模型。请执行：ollama pull qwen2.5:7b",
    agentHint: "Enter 发送 · Shift+Enter 换行 · 可附图片/视频",
    agentAttach: "上传媒体",
    agentAttachHint: "上传图片做以图搜图；上传视频按母版/镜头体检（对齐 Skill D / E）。",
    agentAttachFail: "上传失败",
    agentUploadRejected: "可执行/脚本文件不能作为素材附件上传",
    agentUploading: "上传中…",
    agentDefaultImgAsk: "以图搜图：找出库里相似画面",
    agentDefaultVidAsk: "分析这段上传视频（母版 / 镜头 / 缺封面）",
    agentSugCover: "缺封面盘点",
    agentSugDupes: "近重复",
    agentSugMaintain: "健康巡检",
    agentSugSegment: "找片段",
    agentSugCoverTask: "列出缺封面的素材，优先 silent",
    agentSugDupesTask: "汇报素材库近重复聚类",
    agentSugMaintainTask: "跑 maintain 健康巡检，汇总损坏或不完整素材",
    agentSugSegmentTask: "检索 role:master 母版，再 get_shots 给出可用镜头时间轴——不要编造物理 clip 文件",
    agentOnline: "模型就绪",
    agentOffline: "模型未就绪",
    agentChats: "历史对话",
    agentUntitled: "新对话",
    agentDeleteThread: "删除对话",
    empty: "没有匹配的素材",
    emptyHint: "先跑完试一试，或在此上传文件。",
    loading: "加载中…",
    statTotal: "共",
    tags: "标签",
    mediaType: "媒体类型",
    uploadDefaults: "上传默认分类",
    uploadDefaultsHint: "只对之后上传的文件生效,不会筛选下方列表。",
    formPickSearch: "搜索形式 / 题材 / 用途…",
    formPickEmpty: "无匹配项",
    filterSearch: "搜索",
    filterSort: "排序",
    sysTags: "系统标签",
    clear: "清除筛选",
    save: "保存",
    close: "关闭",
    del: "删除",
    favorite: "收藏",
    unfavorite: "取消收藏",
    favOnly: "仅看收藏",
    select: "选择",
    selCount: "已选 {n} 个",
    selectAll: "全选本页",
    clearSel: "取消选择",
    favMany: "收藏所选",
    delMany: "删除所选",
    deletedMany: "已删除 {n} 个",
    dropUpload: "拖拽文件到此处即可上传",
    batch: "批量管理",
    selHint: "选择素材进行管理",
    copyPath: "复制路径",
    openFile: "打开文件",
    typeSize: "类型 · 大小",
    path: "路径",
    missing: "原文件缺失",
    prev: "上一页",
    next: "下一页",
    pageOf: "已加载 {p} / 共 {t} 条",
    loadMore: "加载更多",
    modeAuto: "检索：自动",
    modeLex: "检索：词法",
    modeSem: "检索：语义",
    sortDefault: "相关",
    sortNewest: "最新",
    sortName: "名称",
    sortSize: "大小",
    hitOf: "「{q}」· {n} 条",
    saved: "已保存",
    deleted: "已删除",
    uploadSummary: "入库 {a} · 重复 {d} · 失败 {f}",
    asideFilter: "筛选",
    asideCollapse: "收起筛选",
    asideExpand: "展开筛选",
    more: "更多",
    searchMode: "检索方式",
    gridAuto: "自适应列数",
    gridTwo: "一行 2 个",
    gridOne: "一行 1 个",
    uploading: "上传中 {name} {pct}%",
    pendingBadge: "理解中",
    tooLarge: "文件过大（上限 2GB），请走链接引用或 CLI 入库",
    error: "素材中心 API 不可用",
    backendHint: "请先启动素材中心：pm2 start ecosystem.config.cjs --only vitual-hub-api",
    hitReason: "命中说明",
    hitBadgeSpeech: "台词",
    hitBadgeFrame: "画面",
    hitBadgeSim: "画面相似",
    hitShot: "镜头",
    zoomTitle: "点击放大",
    img1to1: "1:1 原始尺寸，滚动查看",
    imgFit: "适应窗口 · 点击图片切换 1:1",
    missingStep: "缺步",
    reviewedYes: "已复核",
    reviewedNo: "未复核",
    readyYes: "就绪",
    readyNo: "未就绪",
    readyReason: "就绪原因",
    exportTitle: "导出",
    exportPickLang: "字幕语言",
    bulkExport: "导出",
    bulkExportHint: "交付所选素材：选字幕语言 → 预览计划 → 确认导出",
    exportOnlySource: "仅源视频(无字幕)",
    exportPlan: "预览计划",
    exportConfirm: "确认导出",
    exportDownload: "下载",
    exportResult: "结果",
    subsTitle: "字幕预览",
    subsLang: "语言",
    subsCues: "条",
    subsDuration: "时长",
    subsFilter: "搜索字幕文本…",
    subsCopyText: "复制文本",
    subsDownload: "下载字幕",
    subsLinkedVideo: "关联视频",
    subsSeekHint: "点击字幕跳转到关联视频时间点",
    subsLoadErr: "字幕加载失败",
    copied: "已复制",
    pvTitle: "内容预览",
    pvLoading: "正在读取预览…",
    pvError: "预览读取失败",
    pvEmpty: "文件为空",
    pvEncoding: "编码",
    pvChars: "字符",
    pvLines: "行",
    pvWrap: "自动换行",
    pvMore: "继续加载",
    pvTruncated: "已显示前 {n} 字符",
    pvTableHint: "仅展示前 {r} 行 × {c} 列",
    pvHexTitle: "文件头（十六进制）",
    pvPdfFallback: "若上方未显示 PDF，请在新标签页打开",
    pvFontSample: "字体试样",
    pvMediaErr: "浏览器无法解码该文件",
    pvOpenHint: "请用对应软件打开，或点下方「打开文件」",
    pvReasonSvg: "SVG 以静态图片渲染，脚本不执行",
    pvReasonImage: "相机原片 / HEIC / TIFF 浏览器无法直接显示，可先生成缩略图或用看图软件打开",
    pvReasonMedia: "此容器 / 编码浏览器不一定支持，建议转码为 MP4(H.264) / WebM 或 MP3 / WAV",
    pvReasonOffice: "仅提取文本与单元格，不保留原始排版",
    pvReasonLegacyOffice: "旧版 Office 二进制格式无法解析，另存为 .docx / .xlsx / .pptx 后可预览",
    pvReasonRtf: "RTF 仅做纯文本近似提取，排版不保留",
    pvReasonActive: "此类文件可能含脚本，仅以纯文本展示源码，不会执行",
    pvReasonSniffed: "扩展名未知，按内容嗅探判定为文本",
    pvReasonNoRenderer: "此格式没有浏览器内置渲染器，下方展示文件头字节",
    pvReasonParseErr: "预览解析失败，已降级为文件头视图",
    collMode: "合集",
    collModeHint: "用 Tab 切换：合集 / 散件 / 全部平铺",
    collFlat: "全部",
    collSection: "合集",
    collLooseSection: "散件",
    collEmpty: "当前结果里没有合集",
    collLooseEmpty: "当前结果里没有散件",
    collTitle: "视频合集",
    collCount: "{n} 项",
    collExpand: "展开",
    collCollapse: "收起",
    collFilterJob: "只看此合集",
    collSelectAll: "全选此合集",
    collDeselectAll: "取消全选",
    collSubsPack: "字幕/翻译",
    collAlbumTitle: "合集",
    addToAlbum: "加入合集",
    addToAlbumHint: "可选流水线视频合集或我的合集；也可在下方新建",
    albumNew: "新建合集",
    albumNamePh: "合集名称",
    albumCreate: "创建并加入",
    albumAdded: "已加入合集",
    albumEmpty: "还没有合集 — 在下方新建",
    albumMine: "我的合集",
    albumRename: "重命名",
    albumRenamePh: "新合集名称",
    albumRenamed: "已重命名合集",
    albumDelete: "删除合集",
    albumDeleteConfirm: "解散合集「{name}」？素材文件保留，只去掉分组。",
    albumDeleted: "已解散合集",
    jobDissolve: "解散合集",
    jobDissolveConfirm: "解散视频合集「{name}」？文件保留，仅清除成员上的 job: 归属。",
    leaveColl: "移出合集",
    leaveCollHint: "选择要把所选素材移出的合集",
    leaveCollEmpty: "所选素材不在任何合集中",
    leaveCollConfirm: "将 {n} 个素材移出合集「{name}」？",
    leftColl: "已移出合集",
    collManage: "管理",
    moveMany: "移动",
    moveManyHint: "为所选素材设置内容形式",
    moveForm: "内容形式",
    movedMany: "已移动 {n} 个",
    bulkWorking: "处理中…",
    exitSelect: "完成",
  },
};

const zhHant: UiCopy = {
  feed: {
    kicker: "已發布",
    headline: "影片筆記列表",
    lede: "瀏覽已完成轉寫、翻譯並匯出的影片筆記。",
    cta: "查看筆記",
    empty: "還沒有已發布的筆記。請先在首頁處理一條影片。",
    searchPlaceholder: "搜尋標題、主題或要點…",
    colTitle: "標題",
    colPlatform: "平台",
    colTopic: "主題",
    colHighlights: "要點預覽",
    colPoints: "條數",
    colAction: "操作",
    pagePrev: "上一頁",
    pageNext: "下一頁",
    pageStatus: "第 {from}–{to} 條，共 {total} 條",
    perPage: "每頁",
    noResults: "沒有匹配的筆記。",
  },
  article: {
    notes: "總結",
    overview: "總體總結",
    openNotes: "查看筆記",
    closeNotes: "關閉",
    focuses: "重點",
    keyPoints: "要點",
    hardPoints: "難點",
    source: "來源",
    feed: "列表",
    captions: "逐句字幕",
    downloadCaptions: "下載字幕（.srt）",
    downloadNotes: "下載筆記",
    downloadClips: "下載 MP4 片段",
    downloadClipItem: "片段",
    downloadClipFile: "下載",
    previewClip: "預覽",
    viewFrame: "點擊查看",
    mediaPreview: "畫面",
    mediaOpen: "查看畫面",
    mediaGifKind: "動圖",
    mediaTabClip: "MP4",
    mediaBack: "返回列表",
    mediaCount: "{n} 項",
    clipsEmpty:
      "還沒有 MP4 片段。請在首頁「② MP4 片段」填寫開始/結束秒（例如 10→20），再點生成。上方「① GIF 時長」不會出現在這裡。",
    segmentCaptions: "該片段對應字幕",
    downloadSegmentCaptions: "下載片段字幕（.srt）",
    disclaimer: "本站只整理文字步驟與短片段，不託管完整原影片。完整示範請到原平台。",
    watchYoutube: "去 YouTube 觀看",
    watchBilibili: "去 B 站觀看",
    watchDouyin: "去抖音觀看",
    unlock: "看一段廣告，解鎖完整筆記",
    unlocking: "廣告播放中",
    lockedHint: "重點和難點在廣告後開放。",
    morePoints: "還有 {n} 條",
    remixPlay: "9:16 豎屏包裝（字幕疊在畫面上，不燒進影片）",
  },
  nav: {
    language: "語言",
    brand: "Vitual",
    workbench: "裁剪",
    feed: "列表",
    ask: "問問一桌",
    hub: "素材中心",
    crawler: "素材採集",
    menu: "選單",
    themeLight: "淺色",
    themeDark: "深色",
    themeToLight: "切換到淺色",
    themeToDark: "切換到深色",
  },
  try: {
    ...zh.try,
    kicker: "處理單條影片",
    headline: "貼上連結，或上傳本機影片",
    lede: "貼上連結或上傳影片，自動轉寫並生成分語言筆記、字幕與步驟片段。支援 B 站、YouTube、抖音及本機 mp4/mov；本地處理，約 30–90 分鐘。",
    tabUrl: "貼上連結",
    tabUpload: "上傳檔案",
    urlLabel: "影片連結",
    fileLabel: "影片檔案",
    submit: "生成筆記",
    reset: "重置",
    openNotes: "查看筆記",
    viewTabsLabel: "工作台視圖",
    viewNew: "新任務",
    viewActive: "進行中",
    viewActiveEmpty: "目前沒有進行中的任務。在「新任務」提交後即可在這裡追蹤進度。",
    viewDone: "已完成",
    viewDoneEmpty: "這裡還沒有記錄。已完成或失敗的任務會顯示在這裡。",
    batchJobsTitle: "批量任務",
    currentJobsTitle: "當前任務",
    batchSummary: "共 {total} 個合集 · {running} 進行中 · {queued} 排隊",
    historyTitle: "任務歷史",
    historyEmpty: "暫無任務。在上方提交後，這裡會顯示狀態與進度。",
    historyRefresh: "重新整理",
    historyRefreshing: "重新整理中…",
    historyManualTag: "命令列",
    historyUpdatedAgo: "{n} 秒前更新",
    historyGroupTag: "合集",
    historyGroupCount: "{n} 項任務",
    progressNow: "當前：{stage}",
    progressEta: "約剩餘 {time}",
    etaSeconds: "{n} 秒",
    etaMinutes: "{n} 分鐘",
    etaHours: "{n} 小時",
    expand: "展開詳情",
    collapse: "收起詳情",
    detailTitle: "任務詳情",
    detailLoading: "正在載入詳情…",
    detailEmpty: "該任務沒有子任務。",
    jobCancel: "取消整包",
    jobRetry: "重跑",
    jobDelete: "刪除",
    jobDeleteConfirm: "刪除「{name}」下的 {n} 條已完成任務？只移除佇列記錄，檔案和筆記保留。",
    openFile: "開啟檔案",
    openFolder: "開啟所在資料夾",
    queuePause: "暫停佇列",
    queueResume: "繼續佇列",
    queuePaused: "佇列已暫停 — 進行中的任務跑完後不再啟動新任務。",
    statusCancelled: "已取消",
    statusPublished: "已發布",
    statusPartial: "部分完成",
    stepLangChips: "語言",
    stepRetry: "重試該語",
    stepsSummary: "語言 {done}/{total}",
    waitingDeps: "等待依賴 {dep} 就緒後才會開始。",
    laneFull: "本軌槽位已滿，有空位會自動開跑。",
    stageFailed: "失敗",
    stageCancelled: "已取消",
    modulesSection: "本次工作流",
    moduleTranslate: "字幕翻譯",
    moduleNotes: "結構化筆記",
    moduleClips: "切片",
    modulesHint: "點頂部開關選擇本輪工作流；灰色為未上線。",
    workflowRailSource: "來源",
    workflowRailTranslate: "翻譯",
    workflowRailNotes: "筆記",
    workflowRailClips: "切片",
    workflowRailDehardsub: "去燒錄字幕",
    workflowRailDeblur: "去模糊",
    workflowRailEnhance: "增強",
    workflowRailCompress: "壓縮",
    workflowRailConcat: "拼接",
    workflowRailRemix: "二創",
    workflowRailRemixSoon: "待重立 · 剪輯/配音/換人",
    workflowRailPublish: "發布",
    workflowRailSoon: "待上線",
    workflowRailHint:
      "雙軌：內容軌（翻譯/筆記）可與媒體軌（去燒錄 → 切片∥後處理）並行。",
    workflowRailContentLane: "內容軌",
    workflowRailMediaLane: "媒體軌",
    inputFromLabel: "輸入來自",
    inputFromAuto: "自動（上一步產物）",
    inputFromSource: "源片",
    langsSearch: "搜尋語言",
    langsEmpty: "無匹配語言",
  },
  ask: {
    lede: "基於專案知識庫（Milvus 向量庫 + 本地大模型）回答問題，答案附引用來源。",
    placeholder: "向知識庫提問，例如：有哪些職場資產包？分別多少錢？",
  },
  hub: {
    ...zh.hub,
    collMode: "合集",
    collModeHint: "用 Tab 切換：合集 / 散件 / 全部平鋪",
    collFlat: "全部",
    collSection: "合集",
    collLooseSection: "散件",
    collEmpty: "目前結果裡沒有合集",
    collLooseEmpty: "目前結果裡沒有散件",
    collTitle: "影片合集",
    collCount: "{n} 項",
    collExpand: "展開",
    collCollapse: "收起",
    collFilterJob: "只看此合集",
    collSelectAll: "全選此合集",
    collDeselectAll: "取消全選",
    collSubsPack: "字幕/翻譯",
    collAlbumTitle: "合集",
    addToAlbum: "加入合集",
    addToAlbumHint: "可選流水線影片合集或我的合集；也可在下方新建",
    albumNew: "新建合集",
    albumNamePh: "合集名稱",
    albumCreate: "建立並加入",
    albumAdded: "已加入合集",
    albumEmpty: "還沒有合集 — 在下方新建",
    albumMine: "我的合集",
    albumRename: "重新命名",
    albumRenamePh: "新合集名稱",
    albumRenamed: "已重新命名合集",
    albumDelete: "刪除合集",
    albumDeleteConfirm: "解散合集「{name}」？素材檔保留，只去掉分組。",
    albumDeleted: "已解散合集",
    jobDissolve: "解散合集",
    jobDissolveConfirm: "解散影片合集「{name}」？檔案保留，僅清除成員上的 job: 歸屬。",
    leaveColl: "移出合集",
    leaveCollHint: "選擇要把所選素材移出的合集",
    leaveCollEmpty: "所選素材不在任何合集中",
    leaveCollConfirm: "將 {n} 個素材移出合集「{name}」？",
    leftColl: "已移出合集",
    collManage: "管理",
    moveMany: "移動",
    moveManyHint: "為所選素材設定內容形式",
    moveForm: "內容形式",
    movedMany: "已移動 {n} 個",
    bulkWorking: "處理中…",
    exitSelect: "完成",
    kicker: "素材",
    headline: "素材中心",
    lede: "流水線產物與上傳檔案統一編目：影片、靜音畫面、音軌、字幕、筆記。",
    searchPh: "搜尋檔名、標籤，或畫面裡的東西…",
    kindVideos: "影片",
    kindAudio: "音軌",
    fSilent: "靜音",
    fGif: "動圖",
    fRaw: "相機原片",
    fSubs: "字幕",
    fTranslate: "翻譯",
    fText: "筆記",
    fData: "資料/程式",
    kindProject: "工程",
    kindVector: "向量",
    kindModel3d: "三維",
    kindFont: "字型",
    kindOther: "其他",
    upload: "上傳",
    refresh: "重新整理",
    openCrop: "開啟裁剪工作台",
    openAgent: "AI Agent",
    agentHeadline: "素材 AI Agent",
    agentLede: "獨立 Agent 工作台：檢索、job 體檢、近重複、缺封面、鏡頭。可上傳圖片/影片入庫，再以圖搜圖或按母版方案 A 分析。",
    agentPh: "給 Agent 發訊息… 也可拖入圖片/影片",
    agentSend: "傳送",
    agentStop: "停止",
    agentNew: "新對話",
    agentBack: "返回素材目錄",
    agentRunning: "Agent 執行中…",
    agentEmpty: "想讓我對素材庫做什麼？",
    agentNoModel: "未偵測到本機對話模型。請執行：ollama pull qwen2.5:7b",
    agentHint: "Enter 傳送 · Shift+Enter 換行 · 可附圖片/影片",
    agentAttach: "上傳媒體",
    agentAttachHint: "上傳圖片做以圖搜圖；上傳影片按母版/鏡頭體檢（對齊 Skill D / E）。",
    agentAttachFail: "上傳失敗",
    agentUploadRejected: "可執行/腳本檔案不能作為素材附件上傳",
    agentUploading: "上傳中…",
    agentDefaultImgAsk: "以圖搜圖：找出庫裡相似畫面",
    agentDefaultVidAsk: "分析這段上傳影片（母版 / 鏡頭 / 缺封面）",
    agentSugCover: "缺封面盤點",
    agentSugDupes: "近重複",
    agentSugMaintain: "健康巡檢",
    agentSugSegment: "找片段",
    agentSugCoverTask: "列出缺封面的素材，優先 silent",
    agentSugDupesTask: "彙報素材庫近重複聚類",
    agentSugMaintainTask: "跑 maintain 健康巡檢，彙總損壞或不完整素材",
    agentSugSegmentTask: "檢索 role:master 母版，再 get_shots 給出可用鏡頭時間軸——不要編造物理 clip 檔",
    agentOnline: "模型就緒",
    agentOffline: "模型未就緒",
    agentChats: "歷史對話",
    agentUntitled: "新對話",
    agentDeleteThread: "刪除對話",
    empty: "沒有符合的素材",
    emptyHint: "先跑完試一試，或在此上傳檔案。",
    loading: "載入中…",
    clear: "清除篩選",
    save: "儲存",
    close: "關閉",
    del: "刪除",
    favorite: "收藏",
    unfavorite: "取消收藏",
    favOnly: "僅看收藏",
    select: "選擇",
    selCount: "已選 {n} 個",
    selectAll: "全選本頁",
    clearSel: "取消選擇",
    favMany: "收藏所選",
    delMany: "刪除所選",
    deletedMany: "已刪除 {n} 個",
    dropUpload: "拖拽檔案至此即可上傳",
    batch: "批次管理",
    selHint: "選擇素材進行管理",
    copyPath: "複製路徑",
    openFile: "開啟檔案",
    typeSize: "類型 · 大小",
    path: "路徑",
    missing: "原檔缺失",
    prev: "上一頁",
    next: "下一頁",
    pageOf: "已載入 {p} / 共 {t} 筆",
    loadMore: "載入更多",
    modeAuto: "檢索：自動",
    modeLex: "檢索：詞法",
    modeSem: "檢索：語意",
    sortDefault: "相關",
    sortNewest: "最新",
    sortName: "名稱",
    sortSize: "大小",
    hitOf: "「{q}」· {n} 筆",
    saved: "已儲存",
    deleted: "已刪除",
    uploadSummary: "入庫 {a} · 重複 {d} · 失敗 {f}",
    asideFilter: "篩選",
    asideCollapse: "收起篩選",
    asideExpand: "展開篩選",
    more: "更多",
    searchMode: "檢索方式",
    mediaType: "媒體類型",
    uploadDefaults: "上傳預設分類",
    uploadDefaultsHint: "只對之後上傳的檔案生效,不會篩選下方列表。",
    formPickSearch: "搜尋形式 / 題材 / 用途…",
    formPickEmpty: "無符合項",
    filterSearch: "搜尋",
    filterSort: "排序",
    sysTags: "系統標籤",
    gridAuto: "自適應列數",
    gridTwo: "一行 2 個",
    gridOne: "一行 1 個",
    uploading: "上傳中 {name} {pct}%",
    pendingBadge: "理解中",
    tooLarge: "檔案過大（上限 2GB），請走連結引用或 CLI 入庫",
    error: "素材中心 API 不可用",
    backendHint: "請先啟動素材中心：pm2 start ecosystem.config.cjs --only vitual-hub-api",
    hitReason: "命中說明",
    hitBadgeSpeech: "台詞",
    hitBadgeFrame: "畫面",
    hitBadgeSim: "畫面相似",
    hitShot: "鏡頭",
    zoomTitle: "點擊放大",
    img1to1: "1:1 原始尺寸，捲動檢視",
    imgFit: "適應視窗 · 點擊圖片切換 1:1",
    missingStep: "缺步",
    reviewedYes: "已覆核",
    reviewedNo: "未覆核",
    readyYes: "就緒",
    readyNo: "未就緒",
    readyReason: "就緒原因",
    exportTitle: "匯出",
    exportPickLang: "字幕語言",
    bulkExport: "匯出",
    bulkExportHint: "交付所選素材：選字幕語言 → 預覽計劃 → 確認匯出",
    exportOnlySource: "僅源視頻(無字幕)",
    exportPlan: "預覽計劃",
    exportConfirm: "確認匯出",
    exportDownload: "下載",
    exportResult: "結果",
    subsTitle: "字幕預覽",
    subsLang: "語言",
    subsCues: "條",
    subsDuration: "時長",
    subsFilter: "搜尋字幕文字…",
    subsCopyText: "複製文字",
    subsDownload: "下載字幕",
    subsLinkedVideo: "關聯視頻",
    subsSeekHint: "點擊字幕跳轉到關聯視頻時間點",
    subsLoadErr: "字幕載入失敗",
    copied: "已複製",
    pvTitle: "內容預覽",
    pvLoading: "正在讀取預覽…",
    pvError: "預覽讀取失敗",
    pvEmpty: "檔案為空",
    pvEncoding: "編碼",
    pvChars: "字元",
    pvLines: "行",
    pvWrap: "自動換行",
    pvMore: "繼續載入",
    pvTruncated: "已顯示前 {n} 字元",
    pvTableHint: "僅展示前 {r} 行 × {c} 欄",
    pvHexTitle: "檔案頭（十六進位）",
    pvPdfFallback: "若上方未顯示 PDF，請在新分頁開啟",
    pvFontSample: "字體試樣",
    pvMediaErr: "瀏覽器無法解碼此檔案",
    pvOpenHint: "請用對應軟體開啟，或點下方「開啟檔案」",
    pvReasonSvg: "SVG 以靜態圖片呈現，指令碼不執行",
    pvReasonImage: "相機原片 / HEIC / TIFF 瀏覽器無法直接顯示，可先產生縮圖或用看圖軟體開啟",
    pvReasonMedia: "此容器 / 編碼瀏覽器不一定支援，建議轉碼為 MP4(H.264) / WebM 或 MP3 / WAV",
    pvReasonOffice: "僅擷取文字與儲存格，不保留原始排版",
    pvReasonLegacyOffice: "舊版 Office 二進位格式無法解析，另存為 .docx / .xlsx / .pptx 後可預覽",
    pvReasonRtf: "RTF 僅做純文字近似擷取，排版不保留",
    pvReasonActive: "此類檔案可能含指令碼，僅以純文字展示原始碼，不會執行",
    pvReasonSniffed: "副檔名未知，按內容嗅探判定為文字",
    pvReasonNoRenderer: "此格式沒有瀏覽器內建轉譯器，下方展示檔案頭位元組",
    pvReasonParseErr: "預覽解析失敗，已降級為檔案頭檢視",
  },
};

function overlay(partial: {
  feed?: Partial<FeedCopy>;
  article?: Partial<ArticleCopy>;
  nav?: Partial<NavCopy>;
  try?: Partial<TryCopy>;
  ask?: Partial<AskCopy>;
  hub?: Partial<HubCopy>;
}): UiCopy {
  return {
    feed: { ...en.feed, ...partial.feed },
    article: { ...en.article, ...partial.article },
    nav: { ...en.nav, ...partial.nav },
    try: { ...en.try, ...partial.try },
    ask: { ...en.ask, ...partial.ask },
    hub: { ...en.hub, ...partial.hub },
  };
}

export const ui = {
  zh,
  en,
  "zh-Hant": zhHant,
  ru: overlay({
    feed: {
      kicker: "Library",
      headline: "Published video notes",
      cta: "Open notes",
    },
    article: {
      notes: "Конспект",
      focuses: "Главное",
      keyPoints: "Ключевые пункты",
      hardPoints: "Сложные места",
      source: "Источник",
      feed: "Библиотека",
      captions: "Субтитры",
      watchYoutube: "Смотреть демо на YouTube",
      watchBilibili: "Смотреть демо на Bilibili",
      unlock: "Короткая реклама — полный конспект",
      unlocking: "Реклама",
      morePoints: "ещё {n}",
    },
    nav: { language: "Язык", feed: "Библиотека" },
  }),
  ja: overlay({
    feed: {
      kicker: "Library",
      headline: "Published video notes",
      cta: "Open notes",
    },
    article: {
      notes: "まとめ",
      focuses: "重点",
      keyPoints: "要点",
      hardPoints: "注意点",
      source: "出典",
      feed: "一覧",
      captions: "字幕",
      watchYoutube: "YouTubeで実演を見る",
      watchBilibili: "ビリビリで実演を見る",
      unlock: "広告を見て全文を開く",
      unlocking: "広告再生中",
      morePoints: "ほか {n} 件",
    },
    nav: { language: "言語", feed: "一覧" },
  }),
  ko: overlay({
    feed: {
      kicker: "Library",
      headline: "Published video notes",
      cta: "Open notes",
    },
    article: {
      notes: "정리",
      focuses: "핵심",
      keyPoints: "요점",
      hardPoints: "주의점",
      source: "출처",
      feed: "목록",
      captions: "자막",
      watchYoutube: "YouTube에서 시연 보기",
      watchBilibili: "Bilibili에서 시연 보기",
      unlock: "광고를 보면 전체 노트 잠금 해제",
      unlocking: "광고 재생 중",
      morePoints: "{n}개 더",
    },
    nav: { language: "언어", feed: "목록" },
  }),
  pt: overlay({
    feed: { cta: "Ver os passos", },
    article: {
      notes: "Notas",
      focuses: "O essencial",
      keyPoints: "Pontos-chave",
      hardPoints: "Atenção",
      source: "Fonte",
      feed: "Início",
      captions: "Legendas",
      watchYoutube: "Ver a demonstração no YouTube",
      watchBilibili: "Ver a demonstração no Bilibili",
      unlock: "Ver um anúncio para abrir as notas",
      unlocking: "Anúncio",
      morePoints: "mais {n}",
    },
    nav: { language: "Idioma"},
  }),
  de: overlay({
    feed: { cta: "Schritte lesen", },
    article: {
      notes: "Notizen",
      focuses: "Kern",
      keyPoints: "Kernpunkte",
      hardPoints: "Fallstricke",
      source: "Quelle",
      feed: "Start",
      captions: "Untertitel",
      watchYoutube: "Demo auf YouTube ansehen",
      watchBilibili: "Demo auf Bilibili ansehen",
      unlock: "Kurze Werbung — volle Notizen",
      unlocking: "Werbung",
      morePoints: "noch {n}",
    },
    nav: { language: "Sprache"},
  }),
  es: overlay({
    feed: { cta: "Ver los pasos", },
    article: {
      notes: "Notas",
      focuses: "Lo esencial",
      keyPoints: "Puntos clave",
      hardPoints: "Ojo",
      source: "Fuente",
      feed: "Inicio",
      captions: "Subtítulos",
      watchYoutube: "Ver la demo en YouTube",
      watchBilibili: "Ver la demo en Bilibili",
      unlock: "Un anuncio corto desbloquea las notas",
      unlocking: "Anuncio",
      morePoints: "{n} más",
    },
    nav: { language: "Idioma"},
  }),
  fr: overlay({
    feed: { cta: "Lire les étapes", },
    article: {
      notes: "Notes",
      focuses: "L’essentiel",
      keyPoints: "Points clés",
      hardPoints: "Pièges",
      source: "Source",
      feed: "Accueil",
      captions: "Sous-titres",
      watchYoutube: "Voir la démo sur YouTube",
      watchBilibili: "Voir la démo sur Bilibili",
      unlock: "Une pub courte déverrouille les notes",
      unlocking: "Publicité",
      morePoints: "{n} de plus",
    },
    nav: { language: "Langue"},
  }),
  ar: overlay({
    feed: { cta: "اقرأ الخطوات", },
    article: {
      notes: "الملخص",
      focuses: "المحور",
      keyPoints: "النقاط الرئيسية",
      hardPoints: "تنبيهات",
      source: "المصدر",
      feed: "الرئيسية",
      captions: "الترجمة",
      watchYoutube: "شاهد العرض على يوتيوب",
      watchBilibili: "شاهد العرض على بيليبيلي",
      unlock: "إعلان قصير لفتح الملاحظات",
      unlocking: "الإعلان",
      morePoints: "{n} إضافية",
    },
    nav: { language: "اللغة"},
  }),
  hi: overlay({
    feed: { cta: "चरण देखें", },
    article: {
      notes: "सार",
      focuses: "मुख्य बातें",
      keyPoints: "मुख्य बिंदु",
      hardPoints: "सावधानियाँ",
      source: "स्रोत",
      feed: "होम",
      captions: "उपशीर्षक",
      watchYoutube: "YouTube पर डेमो देखें",
      watchBilibili: "Bilibili पर डेमो देखें",
      unlock: "छोटा विज्ञापन — पूरी नोट्स",
      unlocking: "विज्ञापन",
      morePoints: "और {n}",
    },
    nav: { language: "भाषा"},
  }),
  id: overlay({
    feed: { cta: "Lihat langkah", },
    article: {
      notes: "Catatan",
      focuses: "Inti",
      keyPoints: "Poin utama",
      hardPoints: "Yang mudah salah",
      source: "Sumber",
      feed: "Beranda",
      captions: "Teks",
      watchYoutube: "Tonton demo di YouTube",
      watchBilibili: "Tonton demo di Bilibili",
      unlock: "Iklan singkat membuka catatan lengkap",
      unlocking: "Iklan",
      morePoints: "{n} lagi",
    },
    nav: { language: "Bahasa"},
  }),
  vi: overlay({
    feed: { cta: "Xem các bước", },
    article: {
      notes: "Ghi chú",
      focuses: "Trọng tâm",
      keyPoints: "Điểm chính",
      hardPoints: "Dễ sai",
      source: "Nguồn",
      feed: "Trang chủ",
      captions: "Phụ đề",
      watchYoutube: "Xem demo trên YouTube",
      watchBilibili: "Xem demo trên Bilibili",
      unlock: "Xem quảng cáo để mở ghi chú đầy đủ",
      unlocking: "Quảng cáo",
      morePoints: "còn {n}",
    },
    nav: { language: "Ngôn ngữ"},
  }),
  th: overlay({
    feed: { cta: "ดูขั้นตอน", },
    article: {
      notes: "บันทึก",
      focuses: "จุดสำคัญ",
      keyPoints: "ประเด็นสำคัญ",
      hardPoints: "จุดที่พลาดง่าย",
      source: "แหล่งที่มา",
      feed: "หน้าแรก",
      captions: "คำบรรยาย",
      watchYoutube: "ดูเดโมบน YouTube",
      watchBilibili: "ดูเดโมบน Bilibili",
      unlock: "โฆษณาสั้นเพื่อปลดล็อกบันทึกเต็ม",
      unlocking: "โฆษณา",
      morePoints: "อีก {n}",
    },
    nav: { language: "ภาษา"},
  }),
  tr: overlay({
    feed: { cta: "Adımları gör", },
    article: {
      notes: "Notlar",
      focuses: "Özü",
      keyPoints: "Önemli noktalar",
      hardPoints: "Dikkat",
      source: "Kaynak",
      feed: "Ana sayfa",
      captions: "Altyazılar",
      watchYoutube: "Demoyu YouTube’da izle",
      watchBilibili: "Demoyu Bilibili’de izle",
      unlock: "Kısa reklam tam notları açar",
      unlocking: "Reklam",
      morePoints: "{n} tane daha",
    },
    nav: { language: "Dil"},
  }),
} as const satisfies Record<Locale, UiCopy>;

export function t(locale: Locale): UiCopy {
  return ui[locale];
}

export function isRtl(locale: Locale): boolean {
  return locale === "ar";
}

export function interpolate(template: string, n: number): string {
  return template.replace("{n}", String(n));
}

export function fillCopy(
  template: string,
  vars: Record<string, string | number>
): string {
  let out = template;
  for (const [key, val] of Object.entries(vars)) {
    out = out.replaceAll(`{${key}}`, String(val));
  }
  return out;
}
