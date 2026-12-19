import { invoke } from "@tauri-apps/api/core";

export interface Prefs {
  positive_tags: string[];
  negative_tags: string[];
  blocked_tags: string[];
  min_confidence: number;
}

export interface RankRow {
  name: string;
  count: number;
  first_seen: string;
  last_seen: string;
  blocked: boolean;
}

export interface SearchSuggestion {
  keyword: string;
  source_tags: string[];
  reason: string;
  url: string;
}

export interface GuideSection {
  key: string;
  title: string;
  entry: string;
  steps: string[];
  keywords?: string[];
}

export interface OfficialGuide {
  disclaimer: string;
  blocked_keywords: string[];
  sections: GuideSection[];
}

export interface DashboardData {
  total: number;
  positive_hit_analyses: number;
  negative_hit_analyses: number;
  high_risk: number;
  feedback_count: number;
  actions: Record<string, number>;
  top_tags: [string, number][];
  window_days: number;
  category_distribution: { category: string; count: number; share: number }[];
  daily_trend: {
    date: string;
    analyses: number;
    positive_hits: number;
    negative_hits: number;
    blocked_hits: number;
    high_risk: number;
    feedback_count: number;
    like: number;
    not_interested: number;
    watch: number;
    skip: number;
    avg_score: number;
  }[];
  blocked_effect: {
    days: number;
    blocked_hits: number;
    blocked_by_tag: Record<string, number>;
    not_interested_feedback: number;
    daily: { date: string; blocked_hits: number; not_interested_feedback: number }[];
  };
  preference_summary: {
    window_analyses: number;
    positive_match_rate: number;
    negative_match_rate: number;
    avg_score: number;
  };
}

export interface ReportData {
  period: { days: number; start: string; end: string };
  overview: Record<string, any>;
  top_tags: [string, number][];
  category_distribution: { category: string; count: number; share: number }[];
  daily_trend: DashboardData["daily_trend"];
  blocked_effect: DashboardData["blocked_effect"];
  suggestions: SearchSuggestion[];
  highlights: string[];
}

export interface TagsLibrary {
  positive: Record<string, string[]>;
  negative: Record<string, string[]>;
}

export interface SetupStatus {
  browser_running: boolean;
  profile_exists: boolean;
  python_ok: boolean;
  profile_path: string;
}

export interface ProbeResult {
  record_id: number | null;
  metadata: any;
  analysis: any;
  decision: any;
  notes: string[];
}

export interface AutoRecord {
  record_id: number;
  metadata: any;
  analysis: any;
  decision: any;
  execution: { executed: boolean; ok: boolean; detail: string };
}

export interface AutoProgress {
  stage: string;
  index: number;
  total: number;
  title: string;
  action: string;
  score: number;
  dwell: number;
  execution: string;
}

export interface AiStatus {
  ai_base_url: string;
  ai_model: string;
  ai_api_key_configured: boolean;
  ai_timeout: number;
  ai_max_retries: number;
  ai_retry_delay: number;
  min_confidence: number;
}

export const api = {
  getSetupStatus: () => invoke<SetupStatus>("get_setup_status"),
  launchLogin: () => invoke<string>("launch_login"),
  runProbe: () => invoke<ProbeResult>("run_probe"),
  runAuto: (params: {
    maxVideos: number;
    dwell: number;
    execute: boolean;
    maxActions: number;
    dailyActions?: number;
  }) => invoke<AutoRecord[]>("run_auto", params),
  getDashboard: (days: number) => invoke<DashboardData>("get_dashboard", { days }),
  getRank: (limit: number) => invoke<RankRow[]>("get_rank", { limit }),
  getPrefs: () => invoke<Prefs>("get_prefs"),
  updatePrefs: (positive: string[], negative: string[]) =>
    invoke<Prefs>("update_prefs", { positive, negative }),
  blockTag: (tag: string) => invoke<Prefs>("block_tag", { tag }),
  unblockTag: (tag: string) => invoke<Prefs>("unblock_tag", { tag }),
  getTags: () => invoke<TagsLibrary>("get_tags"),
  getSuggest: (limit: number) => invoke<SearchSuggestion[]>("get_suggest", { limit }),
  getGuide: () => invoke<OfficialGuide>("get_guide"),
  getReport: (days: number) => invoke<ReportData>("get_report", { days }),
  getAiStatus: () => invoke<AiStatus>("get_ai_status"),
  openUrl: (url: string) => invoke<void>("open_url", { url }),
};
