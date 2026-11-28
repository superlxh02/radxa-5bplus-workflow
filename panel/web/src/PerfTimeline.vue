<script setup lang="ts">
import { computed } from 'vue'
import type { PerfTimelineEvent } from './types'
const props = defineProps<{ events: PerfTimelineEvent[] }>()
const events = computed(() => props.events.slice(0, 400))
const lanes = computed(() => [...new Set(events.value.map(event => event.lane))].slice(0, 12))
const maxT = computed(() => Math.max(1000, ...events.value.map(event => event.t + (event.dur || 0))))
const ticks = computed(() => Array.from({ length: 6 }, (_, index) => ({ at: index / 5, label: duration(maxT.value * index / 5) })))
const hidden = computed(() => Math.max(0, props.events.length - events.value.length))
function duration(ms: number) {
  if (!Number.isFinite(ms) || ms <= 0) return '0'
  if (ms < 1000) return `${Math.round(ms)}ms`
  if (ms < 60000) return `${(ms / 1000).toFixed(ms < 10000 ? 1 : 0)}s`
  return `${Math.floor(ms / 60000)}m${Math.round((ms % 60000) / 1000)}s`
}
function left(event: PerfTimelineEvent) { return `${Math.min(100, Math.max(0, event.t / maxT.value * 100))}%` }
function width(event: PerfTimelineEvent) {
  const pixels = Math.max(3, (event.dur || 0) / maxT.value * 100)
  return `${Math.min(100, pixels)}%`
}
function kindClass(event: PerfTimelineEvent) { return `kind-${event.kind || 'ok'}` }
function title(event: PerfTimelineEvent) {
  return `${duration(event.t)} · ${event.lane} · ${event.label}${event.dur ? ` · 耗时 ${duration(event.dur)}` : ''}${event.detail ? `\n${event.detail}` : ''}`
}
</script>

<template>
  <div v-if="events.length" class="timeline">
    <div class="timeline-legend">
      <span><i class="swatch ok"></i>正常</span>
      <span><i class="swatch slow"></i>偏慢</span>
      <span><i class="swatch warning"></i>警告</span>
      <span><i class="swatch critical"></i>错误</span>
      <span class="timeline-count">{{ events.length }} 个事件<span v-if="hidden">，已折叠 {{ hidden }} 个</span></span>
    </div>
    <div class="timeline-grid">
      <div class="lane-labels">
        <span class="axis-spacer"></span>
        <span v-for="lane in lanes" :key="lane" class="lane-label" :title="lane">{{ lane }}</span>
      </div>
      <div class="plot">
        <div class="axis">
          <span v-for="tick in ticks" :key="tick.at" :style="{ left: `${tick.at * 100}%` }">{{ tick.label }}</span>
        </div>
        <div v-for="lane in lanes" :key="lane" class="lane">
          <span v-for="tick in ticks" :key="tick.at" class="grid-line" :style="{ left: `${tick.at * 100}%` }"></span>
          <div v-for="(event, index) in events.filter(item => item.lane === lane)" :key="`${lane}-${index}`" class="event" :class="kindClass(event)" :style="{ left: left(event), width: width(event) }" :title="title(event)">
            <span v-if="event.dur && event.dur > maxT * 0.08">{{ duration(event.dur) }}</span>
          </div>
        </div>
        <div class="axis-bottom"><span>开始</span><span>观察窗口 {{ duration(maxT) }}</span></div>
      </div>
    </div>
  </div>
  <div v-else class="timeline-empty">这个工具没有产生可绘制的时序事件；请查看下方指标与原始证据。</div>
</template>

<style scoped>
.timeline{margin-top:12px;border:1px solid #2d3538;border-radius:6px;background:var(--rail);color:#d8e0dd;overflow:hidden;font-family:var(--mono)}
.timeline-legend{display:flex;align-items:center;gap:14px;padding:8px 12px;border-bottom:1px solid #2d3538;background:#111618;color:#9aa7a4;font-family:var(--sans);font-size:11px;flex-wrap:wrap}
.timeline-legend span{display:inline-flex;align-items:center;gap:5px}
.timeline-count{margin-left:auto;color:#7f8d89}
.swatch{width:7px;height:7px;border-radius:1px;display:inline-block;background:#7f8d89}
.swatch.ok{background:#4f9d78}.swatch.slow{background:#c08a3e}.swatch.warning{background:#d59b42}.swatch.critical{background:#d56855}
.timeline-grid{display:grid;grid-template-columns:128px 1fr;min-height:120px}
.lane-labels{display:flex;flex-direction:column;border-right:1px solid #2d3538;background:#121719}
.axis-spacer{height:24px;border-bottom:1px solid #2d3538}
.lane-label{height:32px;display:flex;align-items:center;padding:0 10px;font-size:10px;color:#9aa7a4;border-bottom:1px solid #20282a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.plot{position:relative;min-width:0;background-image:linear-gradient(#1b2224 1px,transparent 1px);background-size:100% 32px;background-position:0 24px}
.axis{height:24px;position:relative;border-bottom:1px solid #2d3538;color:#72817d;font-size:9px}
.axis span{position:absolute;top:6px;transform:translateX(-50%);white-space:nowrap}
.axis span:first-child{transform:none}
.axis span:last-child{transform:translateX(-100%)}
.lane{height:32px;position:relative;border-bottom:1px solid #20282a}
.grid-line{position:absolute;top:0;bottom:0;width:1px;background:#20282a;pointer-events:none}
.event{position:absolute;top:7px;height:18px;min-width:3px;border-radius:2px;background:#3c6f5a;color:#e9f2ee;font-size:9px;line-height:18px;padding-left:3px;overflow:hidden;white-space:nowrap;cursor:default;box-shadow:0 0 0 1px rgba(255,255,255,.06) inset}
.event:hover{filter:brightness(1.22)}
.kind-slow{background:#8a622c}.kind-warning{background:#9a6a25}.kind-critical,.kind-error{background:#934233}
.axis-bottom{display:flex;justify-content:space-between;padding:6px 8px;color:#72817d;font-size:9px}
.timeline-empty{padding:18px;border:1px dashed var(--line);border-radius:6px;color:var(--muted);font-size:12px;margin-top:12px}
</style>
