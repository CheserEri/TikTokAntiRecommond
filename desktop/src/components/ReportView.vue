<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api, type ReportData } from "../api";

const days = ref(7);
const loading = ref(false);
const error = ref("");
const report = ref<ReportData | null>(null);

async function load() {
  loading.value = true;
  error.value = "";
  try {
    report.value = await api.getReport(days.value);
  } catch (err) {
    error.value = String(err);
  } finally {
    loading.value = false;
  }
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // 忽略剪贴板失败
  }
}

onMounted(load);
</script>

<template>
  <div>
    <header class="page-header">
      <div>
        <h1 class="page-title">效果周报</h1>
        <p class="page-desc">汇总近期识别、分类占比、屏蔽反馈和下一步搜索建议</p>
      </div>
      <div class="toolbar">
        <select v-model.number="days" @change="load">
          <option :value="7">近 7 天</option>
          <option :value="14">近 14 天</option>
          <option :value="30">近 30 天</option>
        </select>
        <button class="btn btn-primary" :disabled="loading" @click="load">
          {{ loading ? "生成中..." : "刷新" }}
        </button>
      </div>
    </header>

    <div v-if="error" class="message error">{{ error }}</div>

    <div v-if="loading && !report" class="fade-in">
      <div class="skeleton skeleton-card" style="height: 150px; margin-bottom: 16px"></div>
      <div class="grid-2" style="margin-bottom: 16px">
        <div class="skeleton skeleton-block" style="height: 220px"></div>
        <div class="skeleton skeleton-block" style="height: 220px"></div>
      </div>
      <div class="skeleton skeleton-block" style="height: 200px"></div>
    </div>

    <template v-if="report">
      <div class="card fade-in" style="margin-bottom: 16px">
        <h3 class="card-title">
          核心结论（{{ report.period.start }} ~ {{ report.period.end }}，共 {{ report.period.days }} 天）
        </h3>
        <ul class="highlight-list">
          <li v-for="item in report.highlights" :key="item">{{ item }}</li>
        </ul>
      </div>

      <div class="grid-2" style="margin-bottom: 16px">
        <div class="card">
          <h3 class="card-title">内容分类占比</h3>
          <table class="data-table">
            <thead>
              <tr><th>分类</th><th>条数</th><th>占比</th></tr>
            </thead>
            <tbody>
              <tr v-for="item in report.category_distribution" :key="item.category">
                <td>{{ item.category }}</td>
                <td>{{ item.count }}</td>
                <td>{{ (item.share * 100).toFixed(0) }}%</td>
              </tr>
              <tr v-if="!report.category_distribution.length">
                <td colspan="3" class="muted">暂无数据</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="card">
          <h3 class="card-title">高频标签</h3>
          <div class="chip-group">
            <span v-for="[name, count] in report.top_tags" :key="name" class="tag-chip">
              {{ name }} ×{{ count }}
            </span>
            <span v-if="!report.top_tags.length" class="muted">暂无数据</span>
          </div>
        </div>
      </div>

      <div class="card" style="margin-bottom: 16px">
        <h3 class="card-title">按日趋势</h3>
        <table class="trend-table">
          <thead>
            <tr>
              <th>日期</th><th>分析</th><th>正向命中</th><th>反向命中</th><th>屏蔽命中</th><th>反馈</th><th>平均分</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="day in report.daily_trend" :key="day.date">
              <td>{{ day.date }}</td>
              <td>{{ day.analyses }}</td>
              <td>{{ day.positive_hits }}</td>
              <td>{{ day.negative_hits }}</td>
              <td>{{ day.blocked_hits }}</td>
              <td>{{ day.feedback_count }}</td>
              <td>{{ day.avg_score.toFixed(2) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="card">
        <h3 class="card-title">下一步建议</h3>
        <div class="suggestion-list">
          <div v-for="item in report.suggestions" :key="item.keyword" class="suggestion-item">
            <div>
              <div class="suggestion-keyword">{{ item.keyword }}</div>
              <div class="suggestion-meta">{{ item.reason }}</div>
            </div>
            <div class="toolbar">
              <button class="btn btn-small" @click="copyText(item.keyword)">复制</button>
              <button class="btn btn-small btn-primary" @click="api.openUrl(item.url)">在抖音打开</button>
            </div>
          </div>
          <div v-if="!report.suggestions.length" class="muted">
            暂未设置正向标签，无法生成搜索建议。
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
