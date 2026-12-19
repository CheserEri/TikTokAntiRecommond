<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api } from "./api";
import { autoStageLabel, refreshStatus, taskState } from "./taskStore";
import HomeView from "./components/HomeView.vue";
import DashboardView from "./components/DashboardView.vue";
import TagsView from "./components/TagsView.vue";
import SuggestView from "./components/SuggestView.vue";
import GuideView from "./components/GuideView.vue";
import ReportView from "./components/ReportView.vue";

const tabs = [
  {
    key: "home",
    label: "开始使用",
    icon: "M3 10.5 12 3l9 7.5V21a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z",
  },
  {
    key: "dashboard",
    label: "效果看板",
    icon: "M4 20V10m6 10V4m6 16v-7m4 7H2",
  },
  {
    key: "tags",
    label: "内容倾向与屏蔽",
    icon: "M3 12V4h8l10 10-8 8L3 12zm5-5h.01",
  },
  {
    key: "suggest",
    label: "优质内容发现",
    icon: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zm10 2-4.35-4.35",
  },
  {
    key: "guide",
    label: "官方偏好引导",
    icon: "M12 6.5C10.5 5 8.5 4.5 5 4.5v13c3.5 0 5.5.5 7 2 1.5-1.5 3.5-2 7-2v-13c-3.5 0-5.5.5-7 2zm0 0v13",
  },
  {
    key: "report",
    label: "效果周报",
    icon: "M8 3h8l4 4v14H4V3h4zm0 0v4h8M8 12h8M8 16h5",
  },
] as const;

const views: Record<string, any> = {
  home: HomeView,
  dashboard: DashboardView,
  tags: TagsView,
  suggest: SuggestView,
  guide: GuideView,
  report: ReportView,
};

const active = ref<string>("home");
const currentView = computed(() => views[active.value]);
const progressPercent = computed(() => {
  const progress = taskState.progress;
  if (!progress || !progress.total) return 0;
  return Math.min(100, Math.round((progress.index / progress.total) * 100));
});

function navigate(tab: string) {
  active.value = tab;
  if (tab === "home") {
    void refreshStatus();
  }
}

onMounted(() => {
  void refreshStatus();
  // 空闲时预热看板与标签库缓存，首次进入页面更流畅。
  window.setTimeout(() => {
    void api.getDashboard(7).catch(() => {});
  }, 450);
  window.setTimeout(() => {
    void api.getTags().catch(() => {});
  }, 1200);
});
</script>

<template>
  <div class="app-shell">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 3v3m0 12v3M3 12h3m12 0h3M5.6 5.6l2.1 2.1m8.6 8.6 2.1 2.1m0-12.8-2.1 2.1M7.7 16.3l-2.1 2.1" />
            <circle cx="12" cy="12" r="3.4" />
          </svg>
        </div>
        <div>
          <div class="brand-title">清朗推荐</div>
          <div class="brand-subtitle">抖音推荐内容优化工具</div>
        </div>
      </div>

      <div class="nav-section">工作台</div>
      <nav class="nav-list">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          class="nav-item"
          :class="{ active: active === tab.key }"
          @click="navigate(tab.key)"
        >
          <svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path :d="tab.icon" />
          </svg>
          <span class="nav-label">{{ tab.label }}</span>
          <span v-if="tab.key === 'home' && taskState.autoLoading" class="nav-dot">运行中</span>
        </button>
      </nav>

      <div class="sidebar-spacer"></div>

      <div v-if="taskState.autoLoading" class="sidebar-task">
        <div class="sidebar-task-head">
          <span class="pulse-dot"></span>
          <span>自动浏览进行中</span>
        </div>
        <div class="sidebar-task-main">
          第 {{ taskState.progress?.index ?? 0 }} / {{ taskState.progress?.total ?? taskState.autoMaxVideos }} 条
        </div>
        <div class="mini-progress">
          <div class="mini-progress-fill" :style="{ width: progressPercent + '%' }"></div>
        </div>
        <div class="sidebar-task-sub">{{ autoStageLabel(taskState.progress?.stage) || "启动中..." }}</div>
        <div v-if="taskState.progress?.dwell" class="sidebar-task-sub">
          本条随机观看 {{ taskState.progress.dwell }} 秒
        </div>
      </div>
      <div v-else-if="taskState.autoResults.length" class="sidebar-task sidebar-task-done">
        <div class="sidebar-task-head">
          <span class="done-dot"></span>
          <span>最近自动浏览完成</span>
        </div>
        <div class="sidebar-task-main">{{ taskState.autoResults.length }} 条视频</div>
      </div>

      <div class="sidebar-footer">
        <div class="footer-row">
          <span class="footer-label">模型</span>
          <span class="footer-value">{{ taskState.ai?.ai_model || "未配置" }}</span>
        </div>
        <div class="footer-row">
          <span class="footer-label">阈值</span>
          <span class="footer-value">{{ taskState.ai?.min_confidence ?? "-" }}</span>
        </div>
        <div class="footer-row">
          <span class="footer-label">存储</span>
          <span class="footer-value">本地 SQLite</span>
        </div>
      </div>
    </aside>

    <main class="main-content">
      <Transition name="page" mode="out-in">
        <component :is="currentView" :key="active" @navigate="navigate" />
      </Transition>
    </main>
  </div>
</template>
