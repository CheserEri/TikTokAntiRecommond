<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, type DashboardData } from "../api";
import ChartPanel from "./ChartPanel.vue";

const days = ref(7);
const loading = ref(false);
const error = ref("");
const data = ref<DashboardData | null>(null);

const actionNames: Record<string, string> = {
  like: "延长观看",
  watch: "正常浏览",
  not_interested: "不感兴趣",
  skip: "低置信度跳过",
};

async function load() {
  loading.value = true;
  error.value = "";
  try {
    data.value = await api.getDashboard(days.value);
  } catch (err) {
    error.value = String(err);
  } finally {
    loading.value = false;
  }
}

const actionItems = computed(() => {
  const actions = data.value?.actions || {};
  return Object.entries(actions)
    .filter(([, count]) => count > 0)
    .map(([key, count]) => ({ key, name: actionNames[key] || key, count }));
});

const trendOption = computed(() => {
  const rows = data.value?.daily_trend || [];
  return {
    animationDuration: 650,
    animationEasing: "cubicOut",
    color: ["#4f6ef7", "#10b981", "#f43f5e", "#f59e0b"],
    tooltip: {
      trigger: "axis",
      backgroundColor: "rgba(15, 23, 42, 0.92)",
      borderWidth: 0,
      textStyle: { color: "#f8fafc", fontSize: 12 },
    },
    legend: {
      data: ["分析数", "正向命中", "反向命中", "反馈"],
      bottom: 0,
      icon: "roundRect",
      itemWidth: 10,
      itemHeight: 6,
      textStyle: { color: "#64748b", fontSize: 11 },
    },
    grid: { left: 36, right: 18, top: 24, bottom: 50 },
    xAxis: {
      type: "category",
      data: rows.map((row) => row.date.slice(5)),
      axisLine: { lineStyle: { color: "#e2e8f0" } },
      axisTick: { show: false },
      axisLabel: { color: "#94a3b8", fontSize: 11 },
    },
    yAxis: {
      type: "value",
      minInterval: 1,
      splitLine: { lineStyle: { color: "#f1f5f9", type: "dashed" } },
      axisLabel: { color: "#94a3b8", fontSize: 11 },
    },
    series: [
      {
        name: "分析数",
        type: "line",
        smooth: true,
        symbol: "circle",
        symbolSize: 6,
        lineStyle: { width: 2.4 },
        areaStyle: {
          color: {
            type: "linear",
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: "rgba(79, 110, 247, 0.18)" },
              { offset: 1, color: "rgba(79, 110, 247, 0.01)" },
            ],
          },
        },
        data: rows.map((row) => row.analyses),
      },
      {
        name: "正向命中",
        type: "line",
        smooth: true,
        symbol: "circle",
        symbolSize: 5,
        lineStyle: { width: 2 },
        data: rows.map((row) => row.positive_hits),
      },
      {
        name: "反向命中",
        type: "line",
        smooth: true,
        symbol: "circle",
        symbolSize: 5,
        lineStyle: { width: 2 },
        data: rows.map((row) => row.negative_hits),
      },
      {
        name: "反馈",
        type: "bar",
        barWidth: 10,
        itemStyle: { borderRadius: [4, 4, 0, 0], opacity: 0.85 },
        data: rows.map((row) => row.not_interested + row.blocked_hits),
      },
    ],
  };
});

const categoryOption = computed(() => {
  const rows = data.value?.category_distribution || [];
  return {
    animationDuration: 650,
    animationEasing: "cubicOut",
    color: ["#4f6ef7", "#10b981", "#f59e0b", "#f43f5e", "#8b5cf6", "#0ea5e9", "#64748b"],
    tooltip: {
      trigger: "item",
      backgroundColor: "rgba(15, 23, 42, 0.92)",
      borderWidth: 0,
      textStyle: { color: "#f8fafc", fontSize: 12 },
    },
    legend: {
      type: "scroll",
      bottom: 0,
      icon: "circle",
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: "#64748b", fontSize: 11 },
    },
    series: [
      {
        type: "pie",
        radius: ["42%", "68%"],
        center: ["50%", "44%"],
        avoidLabelOverlap: true,
        itemStyle: { borderRadius: 6, borderColor: "#fff", borderWidth: 2 },
        label: { formatter: "{b}\n{d}%", fontSize: 11, color: "#64748b" },
        labelLine: { length: 8, length2: 6, lineStyle: { color: "#cbd5e1" } },
        data: rows.map((row) => ({ name: row.category, value: row.count })),
      },
    ],
  };
});

onMounted(load);
</script>

<template>
  <div>
    <header class="page-header">
      <div>
        <h1 class="page-title">效果看板</h1>
        <p class="page-desc">查看识别情况、偏好匹配、屏蔽效果与推荐生态变化</p>
      </div>
      <div class="toolbar">
        <select v-model.number="days" @change="load">
          <option :value="7">近 7 天</option>
          <option :value="14">近 14 天</option>
          <option :value="30">近 30 天</option>
        </select>
        <button class="btn btn-primary" :disabled="loading" @click="load">
          <span v-if="loading" class="spinner"></span>
          {{ loading ? "刷新中..." : "刷新" }}
        </button>
      </div>
    </header>

    <div v-if="error" class="message error">{{ error }}</div>

    <div v-if="loading && !data" class="fade-in">
      <div class="stat-grid">
        <div v-for="n in 5" :key="n" class="skeleton skeleton-card"></div>
      </div>
      <div class="grid-2">
        <div class="skeleton skeleton-block"></div>
        <div class="skeleton skeleton-block"></div>
      </div>
    </div>

    <div v-else-if="data" class="fade-in">
      <div class="stat-grid">
        <div class="stat-card">
          <div class="stat-label">累计分析视频</div>
          <div class="stat-value">{{ data.total }}</div>
          <div class="stat-note">近 {{ data.window_days }} 天 {{ data.preference_summary.window_analyses }} 条</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">正向偏好命中</div>
          <div class="stat-value">{{ data.positive_hit_analyses }}</div>
          <div class="stat-note">近期命中率 {{ (data.preference_summary.positive_match_rate * 100).toFixed(0) }}%</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">反向偏好命中</div>
          <div class="stat-value">{{ data.negative_hit_analyses }}</div>
          <div class="stat-note">近期命中率 {{ (data.preference_summary.negative_match_rate * 100).toFixed(0) }}%</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">已执行反馈</div>
          <div class="stat-value">{{ data.feedback_count }}</div>
          <div class="stat-note">不感兴趣反馈 {{ data.blocked_effect.not_interested_feedback }} 次</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">屏蔽标签命中</div>
          <div class="stat-value">{{ data.blocked_effect.blocked_hits }}</div>
          <div class="stat-note">近 {{ data.blocked_effect.days }} 天</div>
        </div>
      </div>

      <div class="grid-2" style="margin-bottom: 16px">
        <div class="card">
          <h3 class="card-title">按日趋势</h3>
          <ChartPanel :option="trendOption" height="300px" />
        </div>
        <div class="card">
          <h3 class="card-title">内容分类占比</h3>
          <ChartPanel :option="categoryOption" height="300px" />
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <h3 class="card-title">偏好与评分</h3>
          <div class="kv-list">
            <span class="kv-key">平均综合分</span>
            <span><strong>{{ data.preference_summary.avg_score }}</strong></span>
            <span class="kv-key">处理建议分布</span>
            <span>
              <template v-if="actionItems.length">
                <span
                  v-for="item in actionItems"
                  :key="item.key"
                  class="badge"
                  :class="item.key === 'not_interested' ? 'badge-red' : item.key === 'skip' ? '' : 'badge-blue'"
                  style="margin: 2px 4px 2px 0"
                >
                  {{ item.name }} ×{{ item.count }}
                </span>
              </template>
              <span v-else class="muted">暂无</span>
            </span>
            <span class="kv-key">高频标签</span>
            <span>
              <template v-if="data.top_tags.length">
                <span v-for="[name, count] in data.top_tags" :key="name" class="badge badge-blue" style="margin: 2px 4px 2px 0">
                  {{ name }} ×{{ count }}
                </span>
              </template>
              <span v-else class="muted">暂无</span>
            </span>
          </div>
        </div>
        <div class="card">
          <h3 class="card-title">屏蔽效果</h3>
          <div class="kv-list">
            <span class="kv-key">屏蔽命中次数</span>
            <span><strong>{{ data.blocked_effect.blocked_hits }}</strong></span>
            <span class="kv-key">不感兴趣反馈</span>
            <span><strong>{{ data.blocked_effect.not_interested_feedback }}</strong></span>
            <span class="kv-key">命中标签分布</span>
            <span>
              <template v-if="Object.keys(data.blocked_effect.blocked_by_tag).length">
                <span v-for="(count, name) in data.blocked_effect.blocked_by_tag" :key="name" class="badge badge-red" style="margin: 2px 4px 2px 0">
                  {{ name }} ×{{ count }}
                </span>
              </template>
              <span v-else class="muted">暂无命中记录</span>
            </span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
