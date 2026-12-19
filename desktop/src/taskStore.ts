import { reactive } from "vue";
import { listen } from "@tauri-apps/api/event";
import {
  api,
  type AiStatus,
  type AutoProgress,
  type AutoRecord,
  type Prefs,
  type ProbeResult,
  type SetupStatus,
} from "./api";

export const taskState = reactive({
  setup: null as SetupStatus | null,
  prefs: null as Prefs | null,
  ai: null as AiStatus | null,

  loginLoading: false,
  loginMessage: "",
  loginError: "",

  probeLoading: false,
  probeResult: null as ProbeResult | null,
  probeError: "",

  autoMode: "dry" as "dry" | "execute",
  autoMaxVideos: 3,
  autoDwell: 5,
  autoLoading: false,
  autoResults: [] as AutoRecord[],
  autoError: "",
  progress: null as AutoProgress | null,
});

listen<AutoProgress>("auto-progress", (event) => {
  taskState.progress = event.payload;
}).catch(() => {});

export function autoStageLabel(stage: string | undefined): string {
  const labels: Record<string, string> = {
    starting: "准备开始",
    analyzing: "正在分析视频",
    watching: "正在观看 / 等待互动",
    done_video: "本条处理完成",
    scrolling: "正在切换下一条",
    finished: "本轮已完成",
  };
  return stage ? labels[stage] || stage : "";
}

export async function refreshStatus() {
  try {
    const [status, prefData, aiData] = await Promise.all([
      api.getSetupStatus(),
      api.getPrefs(),
      api.getAiStatus().catch(() => null),
    ]);
    taskState.setup = status;
    taskState.prefs = prefData;
    taskState.ai = aiData;
  } catch (err) {
    taskState.loginError = String(err);
  }
}

export async function ensureBrowserRunning(): Promise<boolean> {
  try {
    const status = await api.getSetupStatus();
    taskState.setup = status;
    return status.browser_running;
  } catch {
    return false;
  }
}

export async function handleLogin() {
  taskState.loginLoading = true;
  taskState.loginMessage = "";
  taskState.loginError = "";
  try {
    const message = await api.launchLogin();
    taskState.loginMessage = `${message} 请在打开的浏览器窗口中扫码登录抖音网页版。`;
    await refreshStatus();
  } catch (err) {
    taskState.loginError = String(err);
  } finally {
    taskState.loginLoading = false;
  }
}

export async function handleProbe() {
  taskState.probeResult = null;
  taskState.probeError = "";
  if (!(await ensureBrowserRunning())) {
    taskState.probeError =
      "请先完成第 1 步：点击「打开登录浏览器」，保持登录窗口打开并停在抖音推荐流后再识别。";
    return;
  }
  taskState.probeLoading = true;
  try {
    taskState.probeResult = await api.runProbe();
  } catch (err) {
    taskState.probeError = String(err);
  } finally {
    taskState.probeLoading = false;
  }
}

export async function handleAuto() {
  taskState.autoError = "";
  taskState.autoResults = [];
  if (
    !Number.isFinite(taskState.autoMaxVideos) ||
    taskState.autoMaxVideos < 1 ||
    taskState.autoMaxVideos > 20
  ) {
    taskState.autoError = "视频数量必须在 1~20 之间。";
    return;
  }
  if (
    !Number.isFinite(taskState.autoDwell) ||
    taskState.autoDwell < 0 ||
    taskState.autoDwell > 120
  ) {
    taskState.autoError = "每条观看秒数必须在 0~120 之间。";
    return;
  }
  if (!(await ensureBrowserRunning())) {
    taskState.autoError =
      "请先完成第 1 步：点击「打开登录浏览器」，保持登录窗口打开并停在抖音推荐流后再开始自动浏览。";
    return;
  }
  if (taskState.autoMode === "execute") {
    const confirmed = window.confirm(
      "真实执行会使用当前登录的抖音账号自动延长观看或点「不感兴趣」，不会自动点赞，可能影响推荐和账号风控。确认继续？"
    );
    if (!confirmed) return;
  }
  taskState.autoLoading = true;
  taskState.progress = null;
  try {
    taskState.autoResults = await api.runAuto({
      maxVideos: taskState.autoMaxVideos,
      dwell: taskState.autoDwell,
      execute: taskState.autoMode === "execute",
      maxActions: Math.min(taskState.autoMaxVideos, 10),
    });
  } catch (err) {
    taskState.autoError = String(err);
  } finally {
    taskState.autoLoading = false;
    taskState.progress = null;
    await refreshStatus();
  }
}
