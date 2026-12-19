<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as echarts from "echarts";

const props = defineProps<{ option: any; height?: string }>();
const container = ref<HTMLDivElement | null>(null);
let chart: echarts.ECharts | null = null;

function render() {
  if (!container.value) return;
  if (!chart) chart = echarts.init(container.value);
  chart.setOption(props.option || {}, true);
}

function resize() {
  chart?.resize();
}

let observer: ResizeObserver | null = null;

onMounted(() => {
  render();
  window.addEventListener("resize", resize);
  if (container.value && typeof ResizeObserver !== "undefined") {
    observer = new ResizeObserver(() => resize());
    observer.observe(container.value);
  }
});

watch(
  () => props.option,
  () => render(),
  { deep: true }
);

onBeforeUnmount(() => {
  window.removeEventListener("resize", resize);
  observer?.disconnect();
  observer = null;
  chart?.dispose();
  chart = null;
});
</script>

<template>
  <div ref="container" class="chart" :style="{ height: height || '300px' }"></div>
</template>
