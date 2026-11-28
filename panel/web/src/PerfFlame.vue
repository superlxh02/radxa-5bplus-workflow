<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { PerfFlameNode } from './types'

const props = defineProps<{ root: PerfFlameNode | null }>()
const path = ref<PerfFlameNode[]>([])
const ROW = 22
const MAX_BARS = 1400
const MAX_DEPTH = 18

watch(() => props.root, () => { path.value = [] })

const current = computed(() => path.value[path.value.length - 1] || props.root)
const crumbs = computed(() => path.value.map(node => node.name))

interface Bar { name: string; samples: number; x: number; width: number; depth: number; share: number; node: PerfFlameNode }

const layout = computed(() => {
  const root = current.value
  if (!root || root.value <= 0) return { bars: [] as Bar[], height: ROW }
  let remaining = MAX_BARS
  let maxDepth = 0
  const bars: Bar[] = []
  const walk = (node: PerfFlameNode, depth: number, x: number, width: number) => {
    if (remaining <= 0 || depth > MAX_DEPTH || node.value <= 0 || width <= 0.0001) return
    remaining--
    maxDepth = Math.max(maxDepth, depth)
    bars.push({
      name: node.name, samples: node.value, x, width,
      depth, share: (node.value / root.value) * 100, node,
    })
    const children = (node.children || []).filter(child => child.value > 0).sort((a, b) => b.value - a.value)
    if (!children.length) return
    const total = children.reduce((sum, child) => sum + child.value, 0)
    if (!total) return
    let cursor = x
    for (const child of children) {
      const share = Math.min(1, child.value / node.value)
      walk(child, depth + 1, cursor, Math.min(width - (cursor - x), width * share))
      cursor += width * share
    }
  }
  walk(root, 0, 0, 1)
  return { bars, height: Math.max(ROW * 2, (maxDepth + 1) * ROW + 4) }
})

function drill(bar: Bar) {
  if (bar.node.children?.length) path.value = [...path.value, bar.node]
}
function upTo(index: number) {
  path.value = index < 0 ? [] : path.value.slice(0, index + 1)
}
function pct(value: number) {
  if (value >= 10) return value.toFixed(0) + '%'
  if (value >= 1) return value.toFixed(1) + '%'
  return value.toFixed(2) + '%'
}
function clips(name: string) { return name.length > 34 ? name.slice(0, 32) + '…' : name }
</script>

<template>
  <div class="flame">
    <div v-if="!root" class="flame-empty">
      <strong>这次没有可绘制的火焰图</strong>
      <span>perf record 没有采到样本，或目标程序没有带 <code>-g</code> 编译。先换用 cycles 事件，并确认采样时长足够。</span>
    </div>
    <template v-else>
      <div class="flame-head">
        <div class="flame-crumbs">
          <button class="crumb" @click="upTo(-1)">全部样本</button>
          <template v-for="(name, index) in crumbs" :key="index">
            <span class="crumb-sep">/</span>
            <button class="crumb" @click="upTo(index)">{{ name.length > 22 ? name.slice(0, 20) + '…' : name }}</button>
          </template>
        </div>
        <span class="flame-hint">点击有子节点的块放大 · 悬停查看样本占比</span>
      </div>
      <div class="flame-scroll">
        <svg :viewBox="`0 0 1000 ${layout.height}`" :style="{ height: `${Math.min(480, layout.height)}px` }" role="img" aria-label="perf 火焰图">
          <g v-for="(bar, index) in layout.bars" :key="index">
            <rect
              :x="bar.x * 1000 + 0.5"
              :y="bar.depth * ROW + 2"
              :width="Math.max(1, bar.width * 1000 - 1)"
              :height="ROW - 3"
              :class="['flame-bar', `depth-${bar.depth % 6}`, { zoomable: bar.node.children?.length }]"
              @click="drill(bar)"
            >
              <title>{{ bar.name }} · {{ bar.samples }} samples · {{ pct(bar.share) }}（相对当前视图）</title>
            </rect>
            <text
              v-if="bar.width * 1000 > 62"
              :x="bar.x * 1000 + 5"
              :y="bar.depth * ROW + ROW - 6"
              class="flame-label"
            >{{ clips(bar.name) }}</text>
          </g>
        </svg>
      </div>
      <div class="flame-foot">
        <span>{{ layout.bars.length }} 个调用帧</span>
        <span v-if="layout.bars.length >= MAX_BARS">已截断到 {{ MAX_BARS }} 块</span>
        <span>当前视图：{{ current?.name }}</span>
      </div>
    </template>
  </div>
</template>

<style scoped>
.flame { border: 1px solid var(--line); border-radius: var(--r-card); overflow: hidden; background: #101718; color: #e6ece7; }
.flame-empty { min-height: 148px; display: flex; flex-direction: column; gap: 8px; justify-content: center; padding: 24px; color: #a9b6ad; background: var(--surface); }
.flame-empty strong { color: var(--ink); font-size: 14px; }
.flame-empty span { font-size: 12px; line-height: 1.7; max-width: 660px; }
.flame-empty code { font-family: var(--mono); color: var(--ink-2); }
.flame-head { display: flex; justify-content: space-between; gap: 12px; align-items: center; padding: 9px 12px; border-bottom: 1px solid #263338; background: #0c1214; }
.flame-crumbs { display: flex; align-items: center; gap: 2px; min-width: 0; overflow: hidden; }
.crumb { border: 0; background: transparent; color: #c8d6cc; font-size: 11px; font-family: var(--mono); padding: 2px 4px; cursor: pointer; white-space: nowrap; }
.crumb:hover { color: #fff; text-decoration: underline; }
.crumb-sep { color: #53666b; font-size: 11px; }
.flame-hint { color: #7f9188; font-size: 10px; white-space: nowrap; }
.flame-scroll { overflow: auto; background: #0c1214; }
.flame-scroll svg { display: block; width: 100%; min-width: 700px; }
.flame-bar { stroke: #0c1214; stroke-width: .7; }
.flame-bar.zoomable { cursor: pointer; }
.flame-bar:hover { filter: brightness(1.22); }
.depth-0 { fill: #1d5f51; }
.depth-1 { fill: #2e7d4f; }
.depth-2 { fill: #3f6b7d; }
.depth-3 { fill: #a5761c; }
.depth-4 { fill: #c0622c; }
.depth-5 { fill: #6f4b3c; }
.flame-label { fill: #f3f7f3; font-size: 9px; font-family: var(--mono); pointer-events: none; }
.flame-foot { display: flex; gap: 16px; flex-wrap: wrap; padding: 7px 12px; border-top: 1px solid #263338; color: #7f9188; font-size: 10px; font-family: var(--mono); }
@media (max-width: 760px) { .flame-hint { display: none; } }
</style>
