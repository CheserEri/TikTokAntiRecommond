<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api, type Prefs, type RankRow, type TagsLibrary } from "../api";

const tags = ref<TagsLibrary | null>(null);
const prefs = ref<Prefs | null>(null);
const ranks = ref<RankRow[]>([]);
const selectedPositive = ref<string[]>([]);
const selectedNegative = ref<string[]>([]);
const blockedInput = ref("");
const loading = ref(false);
const saving = ref(false);
const message = ref("");
const error = ref("");

function toggle(list: string[], name: string, target: string[] | null = null) {
  const index = list.indexOf(name);
  if (index >= 0) {
    list.splice(index, 1);
  } else {
    list.push(name);
  }
  if (target && !target.includes(name)) {
    target.push(name);
  }
}

function togglePositive(name: string) {
  toggle(selectedPositive.value, name);
}

function toggleNegative(name: string) {
  toggle(selectedNegative.value, name);
}

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const [tagLib, prefData, rankData] = await Promise.all([
      api.getTags(),
      api.getPrefs(),
      api.getRank(30),
    ]);
    tags.value = tagLib;
    prefs.value = prefData;
    ranks.value = rankData;
    selectedPositive.value = [...prefData.positive_tags];
    selectedNegative.value = [...prefData.negative_tags];
  } catch (err) {
    error.value = String(err);
  } finally {
    loading.value = false;
  }
}

async function savePrefs() {
  saving.value = true;
  message.value = "";
  error.value = "";
  try {
    prefs.value = await api.updatePrefs(selectedPositive.value, selectedNegative.value);
    message.value = "偏好标签已保存。";
  } catch (err) {
    error.value = String(err);
  } finally {
    saving.value = false;
  }
}

async function refreshRanks() {
  try {
    ranks.value = await api.getRank(30);
  } catch (err) {
    error.value = String(err);
  }
}

async function addBlocked() {
  const name = blockedInput.value.trim();
  if (!name) return;
  message.value = "";
  error.value = "";
  try {
    prefs.value = await api.blockTag(name);
    blockedInput.value = "";
    message.value = `已屏蔽标签「${name}」，后续命中会持续执行不感兴趣反馈。`;
    await refreshRanks();
  } catch (err) {
    error.value = String(err);
  }
}

async function removeBlocked(name: string) {
  try {
    prefs.value = await api.unblockTag(name);
    message.value = `已取消屏蔽「${name}」。`;
    await refreshRanks();
  } catch (err) {
    error.value = String(err);
  }
}

async function toggleRankBlocked(row: RankRow) {
  if (row.blocked) {
    await removeBlocked(row.name);
  } else {
    try {
      prefs.value = await api.blockTag(row.name);
      message.value = `已屏蔽标签「${row.name}」。`;
      await refreshRanks();
    } catch (err) {
      error.value = String(err);
    }
  }
}

onMounted(load);
</script>

<template>
  <div>
    <header class="page-header">
      <div>
        <h1 class="page-title">内容倾向与标签屏蔽</h1>
        <p class="page-desc">设置希望多看 / 少看的内容方向，并根据标签频率决定屏蔽标签</p>
      </div>
      <div class="toolbar">
        <button class="btn" :disabled="loading" @click="load">重新加载</button>
        <button class="btn btn-primary" :disabled="saving" @click="savePrefs">
          {{ saving ? "保存中..." : "保存偏好" }}
        </button>
      </div>
    </header>

    <div v-if="error" class="message error">{{ error }}</div>
    <div v-if="message" class="message">{{ message }}</div>

    <div v-if="loading && !tags" class="fade-in">
      <div class="grid-2" style="margin-bottom: 16px">
        <div class="skeleton skeleton-block"></div>
        <div class="skeleton skeleton-block"></div>
      </div>
      <div class="grid-2">
        <div class="skeleton skeleton-card" style="height: 160px"></div>
        <div class="skeleton skeleton-card" style="height: 160px"></div>
      </div>
    </div>

    <div v-if="tags" class="grid-2 fade-in" style="margin-bottom: 16px">
      <div class="card">
        <h3 class="card-title">正向倾向标签（希望多看）</h3>
        <div v-for="(children, category) in tags.positive" :key="category" class="library-group">
          <div class="library-category">一级分类</div>
          <div class="chip-group">
            <button
              class="tag-chip category"
              :class="{ inactive: !selectedPositive.includes(category) }"
              @click="togglePositive(category)"
            >
              {{ category }}
            </button>
            <button
              v-for="child in children"
              :key="child"
              class="tag-chip"
              :class="{ inactive: !selectedPositive.includes(child) }"
              @click="togglePositive(child)"
            >
              {{ child }}
            </button>
          </div>
        </div>
      </div>

      <div class="card">
        <h3 class="card-title">反向倾向标签（希望少看）</h3>
        <div v-for="(children, category) in tags.negative" :key="category" class="library-group">
          <div class="library-category">一级分类</div>
          <div class="chip-group">
            <button
              class="tag-chip category"
              :class="{ inactive: !selectedNegative.includes(category) }"
              @click="toggleNegative(category)"
            >
              {{ category }}
            </button>
            <button
              v-for="child in children"
              :key="child"
              class="tag-chip"
              :class="{ inactive: !selectedNegative.includes(child) }"
              @click="toggleNegative(child)"
            >
              {{ child }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <div v-if="tags" class="grid-2 fade-in">
      <div class="card">
        <h3 class="card-title">屏蔽标签决策</h3>
        <p class="muted">
          命中已屏蔽标签的视频会优先执行「不感兴趣」反馈；分类屏蔽会同时覆盖其下的二级标签。
        </p>
        <div class="toolbar" style="margin-top: 12px">
          <input
            v-model="blockedInput"
            type="text"
            placeholder="输入要屏蔽的标签名"
            style="flex: 1"
            @keyup.enter="addBlocked"
          />
          <button class="btn btn-danger" @click="addBlocked">屏蔽标签</button>
        </div>
        <div class="blocked-row">
          <template v-if="prefs && prefs.blocked_tags.length">
            <span v-for="name in prefs.blocked_tags" :key="name" class="tag-chip blocked">
              {{ name }}
              <button class="btn btn-small" style="margin-left: 8px" @click="removeBlocked(name)">取消</button>
            </span>
          </template>
          <span v-else class="muted">目前还没有屏蔽标签。</span>
        </div>
      </div>

      <div class="card">
        <h3 class="card-title">标签频率排行</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>#</th>
              <th>标签</th>
              <th>遇到次数</th>
              <th>状态</th>
              <th>决策</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, index) in ranks" :key="row.name">
              <td>{{ index + 1 }}</td>
              <td>{{ row.name }}</td>
              <td>{{ row.count }}</td>
              <td>
                <span class="badge" :class="row.blocked ? 'badge-red' : 'badge-blue'">
                  {{ row.blocked ? "已屏蔽" : "未屏蔽" }}
                </span>
              </td>
              <td>
                <button class="btn btn-small" @click="toggleRankBlocked(row)">
                  {{ row.blocked ? "取消屏蔽" : "屏蔽" }}
                </button>
              </td>
            </tr>
            <tr v-if="!ranks.length">
              <td colspan="5" class="muted">暂无标签频率记录，先运行识别或自动浏览。</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>
