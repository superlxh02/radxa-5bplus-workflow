<script setup lang="ts">
import { computed } from 'vue'
const props = withDefaults(defineProps<{values:number[],color?:string,height?:number,max?:number,area?:boolean}>(),{color:'#159c81',height:120,area:true})
const points = computed(()=>{const values=props.values.filter(Number.isFinite);const max=props.max || Math.max(1,...values)*1.12;return values.map((v,i)=>`${values.length<2?0:i/(values.length-1)*600},${props.height-5-Math.min(1,Math.max(0,v/max))*(props.height-12)}`).join(' ')})
</script>
<template><svg class="sparkline" :viewBox="`0 0 600 ${height}`" :style="{height:height+'px'}" preserveAspectRatio="none" aria-label="当前会话趋势"><path v-for="fraction in [0,.25,.5,.75,1]" :key="fraction" :d="`M0 ${5+fraction*(height-10)}H600`" stroke="#e8eff1" stroke-dasharray="3 5"/><polygon v-if="area && points" :points="`0,${height} ${points} 600,${height}`" :fill="color" opacity=".07"/><polyline :points="points" fill="none" :stroke="color" stroke-width="1.8" vector-effect="non-scaling-stroke"/></svg></template>
