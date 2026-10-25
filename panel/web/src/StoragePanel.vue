<script setup lang="ts">
import { computed, ref } from 'vue'
const props=defineProps<{disks:any[]}>()
const emit=defineEmits<{browse:[path:string];refresh:[]}>()
const selectedId=ref('')
const selected=computed(()=>props.disks.find(d=>d.id===selectedId.value))
function bytes(value:unknown){if(typeof value!=='number'||!value)return value===0?'0 B':'不可用';const u=['B','KiB','MiB','GiB','TiB'];const n=Math.min(4,Math.floor(Math.log(value)/Math.log(1024)));return `${(value/1024**n).toFixed(n<2?0:1)} ${u[n]}`}
function used(d:any){return d.spaceAvailable&&d.total>0?Math.min(100,d.used/d.total*100):0}
function open(d:any){const target=d.mount||d.partitions?.flatMap((p:any)=>p.mounts||[])[0];if(target)emit('browse',target);else selectedId.value=d.id}
</script>

<template>
 <div class="section-heading"><div><h2>存储介质 <small>{{ disks.length }} 个</small></h2><p class="muted small">双击打开已挂载文件系统，或查看介质与分区详情。</p></div><button class="outline" @click="emit('refresh')">↻ 扫描介质</button></div>
 <section class="media-grid">
  <article v-for="disk in disks" :key="disk.id" class="card medium" tabindex="0" @dblclick="open(disk)" @keydown.enter="open(disk)">
   <div class="card-head"><span class="medium-icon">▱</span><div><h2>{{ disk.name }} <small>{{ disk.kind }}</small></h2><p class="muted small">{{ disk.model||'型号不可用' }}</p></div><span class="chip">{{ disk.removable?'可移动':disk.interface }}</span></div>
   <div class="card-body"><div class="medium-size"><strong>{{ bytes(disk.capacity) }}</strong><code>{{ disk.device }}</code></div><div class="meter"><i :style="{width:used(disk)+'%'}"></i></div><div class="between small muted"><span>{{ disk.mount?(disk.spaceAvailable?`${bytes(disk.used)} 已用 / ${bytes(disk.total)}`:'文件系统空间不可用'):'尚无可访问挂载点' }}</span><b>{{ disk.spaceAvailable?used(disk).toFixed(0)+'%':'—' }}</b></div>
    <p v-if="disk.mount" class="muted micro primary-fs">以上占用：主挂载点 {{ disk.mount }} 的文件系统</p><div class="medium-io"><span>↓ 读取 <b>{{ bytes(disk.readBps) }}/s</b></span><span>↑ 写入 <b>{{ bytes(disk.writeBps) }}/s</b></span></div>
    <div class="partition-short"><button v-for="part in disk.partitions" :key="part.device" :disabled="!part.mounts.length" @click.stop="part.mounts[0]&&emit('browse',part.mounts[0])"><span>▱ {{ part.label||part.name }}</span><small>{{ part.mounts[0]||'未挂载' }} · {{ bytes(part.capacity) }}</small></button><span v-if="!disk.partitions.length" class="muted small">未检测到分区或挂载</span></div>
    <div class="between"><button class="text-button" @click.stop="selectedId=disk.id">介质详情 →</button><button class="outline" :disabled="!disk.mount&&!disk.partitions.some((p:any)=>p.mounts.length)" @click.stop="open(disk)">打开文件</button></div>
   </div>
  </article>
 </section>
 <div v-if="!disks.length" class="card empty">未检测到宿主存储介质。</div>
 <p class="page-hint">容量按实际介质与文件系统分别展示；同一分区的绑定挂载不会计作新盘。USB 等介质接入后可重新扫描。文件操作遵循 dev-lxh 的访问权限。</p>
 <div v-if="selected" class="modal-backdrop" @click.self="selectedId=''"><section class="modal medium-modal"><div class="card-head"><div><h2>{{ selected.name }} · 介质详情</h2><p class="muted small">{{ selected.device }}</p></div><button class="icon-button" @click="selectedId=''">×</button></div>
  <dl class="detail-list medium-details"><div v-for="[name,value] in [['介质类型',selected.kind],['型号',selected.model],['厂商',selected.manufacturer],['序列 / CID',selected.serial],['固件版本',selected.firmware],['接口',selected.interface],['总线 / 协商速率',selected.busMode],['介质容量',bytes(selected.capacity)],['逻辑扇区',selected.logicalBlockBytes?bytes(selected.logicalBlockBytes):null],['物理扇区',selected.physicalBlockBytes?bytes(selected.physicalBlockBytes):null],['可移动',selected.removable?'是':'否'],['介质只读',selected.readOnly?'是':'否'],['旋转介质',selected.rotational?'是':'否'],['累计读取（本次启动）',bytes(selected.readBytes)],['累计写入（本次启动）',bytes(selected.writtenBytes)]]" :key="String(name)"><dt>{{ name }}</dt><dd>{{ value||'驱动未提供' }}</dd></div></dl>
  <div class="card-head"><h2>分区与挂载点</h2></div><div class="table-scroll"><table><thead><tr><th>分区</th><th>文件系统 / 标签</th><th>容量 / 可用</th><th>挂载点</th></tr></thead><tbody><tr v-for="part in selected.partitions" :key="part.device"><td><code>{{ part.device }}</code><small v-if="part.readOnly" class="block">只读</small></td><td>{{ part.filesystem||'未识别' }}<small class="block muted">{{ part.label||'无标签' }}</small><code class="block muted">{{ part.uuid||'' }}</code></td><td>{{ bytes(part.capacity) }}<small class="block muted">{{ part.mounts.length?(part.spaceAvailable?bytes(part.available)+' 可用':'空间不可用'):'未挂载' }}</small></td><td><button v-for="mount in part.mounts" :key="mount" class="mount-link" @click="emit('browse',mount);selectedId=''">▱ {{ mount }} →</button><span v-if="!part.mounts.length" class="muted">未挂载</span></td></tr></tbody></table></div><div class="modal-foot"><button class="outline" @click="selectedId=''">关闭</button></div>
 </section></div>
</template>

<style scoped>
.media-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;margin-bottom:18px}.medium{cursor:default}.medium:hover{border-color:#a8cfc4}.medium .card-head{justify-content:flex-start}.medium .card-head>.chip{margin-left:auto}.medium-icon{display:grid;place-items:center;width:43px;height:43px;border-radius:10px;background:var(--teal-soft);color:var(--teal);font-size:28px}.medium-size{display:flex;justify-content:space-between;align-items:center;margin:5px 0 18px}.medium-size strong{font-size:25px}.medium .meter{margin-bottom:9px}.primary-fs{margin-top:9px}.medium-io{display:flex;gap:26px;padding:21px 0;color:var(--muted);font-size:11px}.medium-io b{display:block;color:var(--ink);margin-top:5px;font-size:14px}.partition-short{border-top:1px solid var(--line);border-bottom:1px solid var(--line);padding:9px 0;margin-bottom:16px;min-height:51px}.partition-short button{width:100%;display:flex;justify-content:space-between;gap:8px;text-align:left;padding:7px 0}.partition-short button:hover:not(:disabled){color:var(--teal)}.partition-short small{color:var(--muted)}.medium-modal{width:900px;max-height:90vh;overflow:auto}.medium-details{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 30px}.medium-details dd{max-width:240px;overflow-wrap:anywhere}.mount-link{display:block;color:var(--teal);padding:4px 0;text-align:left}.section-heading p{margin-top:7px}@media(max-width:1100px){.media-grid{grid-template-columns:1fr}}@media(max-width:700px){.medium-details{grid-template-columns:1fr}.partition-short button{flex-wrap:wrap}.medium-size strong{font-size:22px}}
</style>
