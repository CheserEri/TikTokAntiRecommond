<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api, type OfficialGuide } from "../api";

const guide = ref<OfficialGuide | null>(null);
const loading = ref(false);
const error = ref("");
const message = ref("");

async function load() {
  loading.value = true;
  error.value = "";
  try {
    guide.value = await api.getGuide();
  } catch (err) {
    error.value = String(err);
  } finally {
    loading.value = false;
  }
}

async function copyKeywords(keywords: string[]) {
  try {
    await navigator.clipboard.writeText(keywords.join(", "));
    message.value = "关键词已复制，可直接粘贴到抖音屏蔽关键词或搜索栏。";
  } catch (err) {
    message.value = `复制失败：${String(err)}`;
  }
}

onMounted(load);
</script>

<template>
  <div>
    <header class="page-header">
      <div>
        <h1 class="page-title">官方推荐偏好管理引导</h1>
        <p class="page-desc">通过抖音官方功能调整内容偏好，不直接修改平台内部算法</p>
      </div>
      <div class="toolbar">
        <button class="btn btn-primary" :disabled="loading" @click="load">刷新</button>
      </div>
    </header>

    <div v-if="error" class="message error">{{ error }}</div>
    <div v-if="message" class="message">{{ message }}</div>
    <div v-if="guide" class="message">{{ guide.disclaimer }}</div>

    <div v-if="loading && !guide" class="fade-in">
      <div v-for="n in 3" :key="n" class="skeleton skeleton-card" style="height: 128px; margin-bottom: 12px"></div>
    </div>

    <template v-if="guide">
      <div v-for="section in guide.sections" :key="section.key" class="guide-section">
        <h3 class="guide-title">{{ section.title }}</h3>
        <div class="guide-entry">入口：{{ section.entry }}</div>
        <ol class="guide-steps">
          <li v-for="step in section.steps" :key="step">{{ step }}</li>
        </ol>
        <div v-if="section.keywords && section.keywords.length" class="chip-group">
          <span v-for="keyword in section.keywords" :key="keyword" class="tag-chip">{{ keyword }}</span>
          <button class="btn btn-small" @click="copyKeywords(section.keywords || [])">复制关键词</button>
        </div>
      </div>
    </template>
  </div>
</template>
