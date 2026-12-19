<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api, type SearchSuggestion } from "../api";

const limit = ref(15);
const loading = ref(false);
const suggestions = ref<SearchSuggestion[]>([]);
const message = ref("");
const error = ref("");

async function load() {
  loading.value = true;
  error.value = "";
  try {
    suggestions.value = await api.getSuggest(limit.value);
  } catch (err) {
    error.value = String(err);
  } finally {
    loading.value = false;
  }
}

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    message.value = `已复制：${text}`;
  } catch (err) {
    message.value = `复制失败：${String(err)}`;
  }
}

async function open(url: string) {
  try {
    await api.openUrl(url);
  } catch (err) {
    error.value = String(err);
  }
}

onMounted(load);
</script>

<template>
  <div>
    <header class="page-header">
      <div>
        <h1 class="page-title">优质内容发现</h1>
        <p class="page-desc">根据正向标签生成搜索关键词，主动发现优质内容与创作者</p>
      </div>
      <div class="toolbar">
        <select v-model.number="limit" @change="load">
          <option :value="10">10 条</option>
          <option :value="15">15 条</option>
          <option :value="25">25 条</option>
        </select>
        <button class="btn btn-primary" :disabled="loading" @click="load">
          {{ loading ? "生成中..." : "刷新" }}
        </button>
      </div>
    </header>

    <div v-if="error" class="message error">{{ error }}</div>
    <div v-if="message" class="message">{{ message }}</div>

    <div class="suggestion-list fade-in">
      <template v-if="loading && !suggestions.length">
        <div v-for="n in 4" :key="n" class="suggestion-item">
          <div style="flex: 1">
            <div class="skeleton skeleton-line mid"></div>
            <div class="skeleton skeleton-line short" style="margin-bottom: 0"></div>
          </div>
        </div>
      </template>
      <template v-else>
        <div v-for="item in suggestions" :key="item.keyword" class="suggestion-item">
          <div>
            <div class="suggestion-keyword">{{ item.keyword }}</div>
            <div class="suggestion-meta">
              {{ item.reason }}
              <template v-if="item.source_tags.length"> · 来源：{{ item.source_tags.join("、") }}</template>
            </div>
          </div>
          <div class="toolbar">
            <button class="btn btn-small" @click="copy(item.keyword)">复制关键词</button>
            <button class="btn btn-small btn-primary" @click="open(item.url)">在抖音打开</button>
          </div>
        </div>
        <div v-if="!suggestions.length" class="message">
          暂未生成搜索建议，请先在「内容倾向与标签屏蔽」中选择正向标签。
        </div>
      </template>
    </div>
  </div>
</template>
