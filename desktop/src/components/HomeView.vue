<script setup lang="ts">
import { computed } from "vue";
import {
  autoStageLabel,
  handleAuto,
  handleLogin,
  handleProbe,
  refreshStatus,
  taskState,
} from "../taskStore";

const emit = defineEmits<{ (event: "navigate", tab: string): void }>();

const actionLabels: Record<string, string> = {
  like: "正向内容，延长观看",
  watch: "正常浏览",
  not_interested: "建议不感兴趣",
  skip: "低置信度不处理",
};

const browserBadge = computed(() => {
  if (!taskState.setup) return { text: "检测中", cls: "" };
  if (taskState.setup.browser_running) return { text: "登录浏览器运行中", cls: "badge-green" };
  if (taskState.setup.profile_exists) return { text: "已登录，浏览器未运行", cls: "badge-blue" };
  return { text: "尚未登录", cls: "badge-red" };
});

function decisionLabel(action: string): string {
  return actionLabels[action] || action;
}

const progressPercent = computed(() => {
  const p = taskState.progress;
  if (!p || !p.total) return 0;
  return Math.min(100, Math.round((p.index / p.total) * 100));
});

</script>

<template>
  <div>
    <div class="hero">
      <div>
        <h1 class="hero-title">按 4 步开始使用清朗推荐</h1>
        <p class="hero-desc">
          先登录抖音网页版，再设置内容偏好，随后识别当前视频或开启自动浏览反馈。
          第一次使用建议先用「演练模式」查看效果。自动浏览期间可以切换页面，任务会在后台继续执行。
        </p>
      </div>
      <div class="hero-status">
        <span class="badge" :class="browserBadge.cls">{{ browserBadge.text }}</span>
        <span class="badge badge-blue">模型：{{ taskState.ai?.ai_model || "未配置" }}</span>
        <button class="btn btn-small" @click="refreshStatus">刷新状态</button>
      </div>
    </div>

    <div v-if="taskState.loginError" class="message error">{{ taskState.loginError }}</div>
    <div v-if="taskState.loginMessage" class="message">{{ taskState.loginMessage }}</div>

    <div class="steps">
      <div class="step-card">
        <div class="step-number">1</div>
        <div class="step-body">
          <div class="step-head">
            <h3 class="step-title">登录抖音网页版</h3>
            <span class="badge" :class="browserBadge.cls">{{ browserBadge.text }}</span>
          </div>
          <p class="step-desc">
            打开独立登录浏览器，用手机扫码登录抖音网页版。登录完成后保持窗口打开，并切换到「推荐」信息流页面。
            程序会复用这个独立的登录状态，不会读取或上传你的 Cookie。
          </p>
          <div class="step-actions">
            <button class="btn btn-primary" :disabled="taskState.loginLoading" @click="handleLogin">
              {{ taskState.loginLoading ? "正在打开浏览器..." : "打开登录浏览器" }}
            </button>
            <span class="muted">登录后可在浏览器里先浏览几条推荐视频。</span>
          </div>
        </div>
      </div>

      <div class="step-card">
        <div class="step-number">2</div>
        <div class="step-body">
          <div class="step-head">
            <h3 class="step-title">设置内容倾向</h3>
            <span class="badge badge-blue">
              正向 {{ taskState.prefs?.positive_tags.length ?? 0 }} 项 / 反向 {{ taskState.prefs?.negative_tags.length ?? 0 }} 项
            </span>
          </div>
          <p class="step-desc">
            在「内容倾向与标签屏蔽」中选择希望多看的正向标签和希望少看的反向标签。也可以根据刷视频过程中统计到的标签频率，决定屏蔽某个标签。
          </p>
          <div class="step-actions">
            <button class="btn btn-primary" @click="emit('navigate', 'tags')">去设置内容倾向与屏蔽</button>
            <span v-if="taskState.prefs" class="muted">
              当前正向：{{ taskState.prefs.positive_tags.join("、") || "（空）" }}
            </span>
          </div>
        </div>
      </div>

      <div class="step-card">
        <div class="step-number">3</div>
        <div class="step-body">
          <div class="step-head">
            <h3 class="step-title">识别当前播放视频</h3>
            <span class="badge">单条视频分析</span>
          </div>
          <p class="step-desc">
            确保抖音浏览器停留在推荐流并且有视频正在加载，点击下方按钮读取当前视频的标题、作者和话题，并交给大模型做标签判断。
          </p>
          <div class="step-actions">
            <button class="btn btn-primary" :disabled="taskState.probeLoading" @click="handleProbe">
              {{ taskState.probeLoading ? "正在识别..." : "识别当前播放视频" }}
            </button>
            <span class="muted">识别结果会保存到本地历史，可在效果看板查看。</span>
          </div>

          <div v-if="taskState.probeError" class="message error" style="margin-top: 12px">{{ taskState.probeError }}</div>
          <div v-if="taskState.probeResult" class="result-panel">
            <div class="result-line"><strong>标题：</strong>{{ taskState.probeResult.analysis.title || "（未获取到）" }}</div>
            <div class="result-line"><strong>作者：</strong>{{ taskState.probeResult.analysis.author || "（未获取到）" }}</div>
            <div class="result-line">
              <strong>内容标签：</strong>
              <span v-for="tag in taskState.probeResult.analysis.tags" :key="tag.name" class="tag-chip" style="margin-right: 6px">
                {{ tag.name }} {{ tag.confidence.toFixed(2) }}
              </span>
              <span v-if="!taskState.probeResult.analysis.tags.length" class="muted">无</span>
            </div>
            <div class="result-line">
              <strong>处理建议：</strong>
              <span class="badge badge-blue">
                {{ decisionLabel(taskState.probeResult.decision.action) }}（{{ taskState.probeResult.decision.score }}）
              </span>
              {{ taskState.probeResult.decision.reason }}
            </div>
            <div v-if="taskState.probeResult.analysis.engine_notes?.length" class="process-list">
              <div class="muted" style="margin-bottom: 4px">分析过程</div>
              <div v-for="(note, index) in taskState.probeResult.analysis.engine_notes" :key="index">
                {{ index + 1 }}. {{ note }}
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="step-card">
        <div class="step-number">4</div>
        <div class="step-body">
          <div class="step-head">
            <h3 class="step-title">开始自动浏览与反馈</h3>
            <span class="badge">按偏好刷视频</span>
          </div>
          <p class="step-desc">
            程序会根据每条视频的标签与偏好决策自动观看或点「不感兴趣」，默认不自动点赞。观看时长不是固定值：喜爱/正向标签会随机延长，普通内容为随机中等时长，反感或屏蔽标签会随机缩短并快速划过。
            建议先用演练模式确认效果；真实执行会修改账号行为，请自行评估风险。
            任务开始后可以切换到其他页面查看看板，任务不会中断，完成后回到本页即可查看结果。
          </p>
          <div class="form-row">
            <label>运行模式</label>
            <div class="radio-row">
              <label><input v-model="taskState.autoMode" type="radio" value="dry" /> 演练模式（只看建议，不操作账号）</label>
              <label><input v-model="taskState.autoMode" type="radio" value="execute" /> 真实执行（延长观看 / 不感兴趣，不自动点赞）</label>
            </div>
          </div>
          <div class="form-row">
            <label>视频数量</label>
            <input v-model.number="taskState.autoMaxVideos" type="number" min="1" max="20" style="width: 100px" />
            <label>观看基准秒数（按标签随机浮动）</label>
            <input v-model.number="taskState.autoDwell" type="number" min="0" max="120" style="width: 100px" />
          </div>
          <div class="step-actions">
            <button class="btn btn-primary" :disabled="taskState.autoLoading" @click="handleAuto">
              {{ taskState.autoLoading ? "自动浏览中...（后台继续执行，可切换页面）" : "开始自动浏览" }}
            </button>
            <button class="btn" @click="emit('navigate', 'dashboard')">查看效果看板</button>
          </div>

          <div v-if="taskState.autoLoading" class="progress-card">
            <div class="progress-head">
              <strong>
                当前进度：第 {{ taskState.progress?.index ?? 0 }} / {{ taskState.progress?.total ?? taskState.autoMaxVideos }} 条
              </strong>
              <span class="badge badge-blue">{{ autoStageLabel(taskState.progress?.stage) || "启动中" }}</span>
            </div>
            <div class="progress-bar">
              <div class="progress-fill" :style="{ width: progressPercent + '%' }"></div>
            </div>
            <div v-if="taskState.progress?.title" class="result-line">
              <strong>当前视频：</strong>{{ taskState.progress.title }}
            </div>
            <div v-if="taskState.progress?.action" class="result-line">
              <strong>建议：</strong>{{ decisionLabel(taskState.progress.action) }}（{{ taskState.progress.score }}）
              <span v-if="taskState.progress.dwell > 0">
                · <strong>本条随机观看：</strong>{{ taskState.progress.dwell }} 秒
              </span>
            </div>
            <div v-if="taskState.progress?.execution" class="result-line">
              <strong>执行：</strong>{{ taskState.progress.execution }}
            </div>
          </div>

          <div v-if="taskState.autoError" class="message error" style="margin-top: 12px">{{ taskState.autoError }}</div>
          <div v-if="taskState.autoResults.length" class="result-panel">
            <div class="muted" style="margin-bottom: 8px">本轮处理了 {{ taskState.autoResults.length }} 条视频：</div>
            <table class="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>视频</th>
                  <th>建议</th>
                  <th>执行结果</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(item, index) in taskState.autoResults" :key="item.record_id">
                  <td>{{ index + 1 }}</td>
                  <td>{{ String(item.analysis.title || "").replace(/\n/g, " ").slice(0, 36) }}</td>
                  <td>
                    <span class="badge badge-blue">{{ decisionLabel(item.decision.action) }}</span>
                  </td>
                  <td>{{ item.execution?.detail || "-" }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>

    <div class="card quick-links">
      <h3 class="card-title">更多功能</h3>
      <div class="toolbar" style="flex-wrap: wrap">
        <button class="btn" @click="emit('navigate', 'suggest')">优质内容搜索建议</button>
        <button class="btn" @click="emit('navigate', 'guide')">官方推荐偏好引导</button>
        <button class="btn" @click="emit('navigate', 'report')">查看效果周报</button>
      </div>
    </div>
  </div>
</template>
