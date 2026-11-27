<script setup lang="ts">
import { computed, ref } from 'vue'
import Icon from './Icon.vue'
const props=defineProps<{disks:any[];readOnly?:boolean}>()
const emit=defineEmits<{browse:[path:string];refresh:[]}>()
const selectedId=ref('')
const selected=computed(()=>props.disks.find(d=>d.id===selectedId.value))
function bytes(value:unknown){if(typeof value!=='number'||!value)return value===0?'0 B':'不可用';const u=['B','KiB','MiB','GiB','TiB'];const n=Math.min(4,Math.floor(Math.log(value)/Math.log(1024)));return `${(value/1024**n).toFixed(n<2?0:1)} ${u[n]}`}
function used(d:any){return d.spaceAvailable&&d.total>0?Math.min(100,d.used/d.total*100):0}
const totalCapacity=computed(()=>props.disks.reduce((v:number,d:any)=>v+(Number(d.capacity)||0),0))
const usedSpace=computed(()=>props.disks.reduce((v:number,d:any)=>v+(d.spaceAvailable?Number(d.used)||0:0),0))
const ioRate=computed(()=>props.disks.reduce((v:number,d:any)=>v+(Number(d.readBps)||0)+(Number(d.writeBps)||0),0))
const usedPercent=computed(()=>totalCapacity.value>0?Math.round(usedSpace.value/totalCapacity.value*100):0)
function diskIcon(d:any){const kind=String(d?.kind||'');const name=String(d?.name||'').toLowerCase();const device=String(d?.device||'');if(kind==='sd'||/mmc|microsd|^sd/.test(name))return 'sdcard';if(kind==='nvme'||/nvme|ssd/.test(name)||/nvme/i.test(device))return 'ssd';if(kind==='emmc')return 'chip';if(kind==='usb')return 'usb';return 'hdd'}
function open(d:any){const target=d.mount||d.partitions?.flatMap((p:any)=>p.mounts||[])?.[0];if(target)emit('browse',target);else selectedId.value=d.id}
</script>

<template>
 <section class="storage-panel" :class="{'read-only':readOnly}">
  <div class="section-bar">
   <div>
    <h2><Icon name="hdd" :size="16"/>存储介质 <b class="mono count">{{disks.length}}</b></h2>
    <p class="hint">双击打开已挂载文件系统，或查看介质与分区详情。</p>
   </div>
   <div class="section-actions">
    <span v-if="readOnly" class="tag warn">只读</span>
    <button type="button" class="btn" @click="emit('refresh')"><Icon name="refresh" :size="14"/>扫描介质</button>
   </div>
  </div>

  <div class="media-metrics">
   <div><span><Icon name="hdd" :size="14"/>介质数量</span><strong class="mono">{{disks.length}}</strong><small>可用块设备</small></div>
   <div><span><Icon name="layers" :size="14"/>总容量</span><strong class="mono">{{bytes(totalCapacity)}}</strong><small>逻辑介质合计</small></div>
   <div><span><Icon name="ssd" :size="14"/>已用空间</span><strong class="mono">{{bytes(usedSpace)}}</strong><small>占 {{usedPercent}}% · 主挂载点</small></div>
   <div><span><Icon name="network" :size="14"/>实时吞吐</span><strong class="mono">{{bytes(ioRate)}}/s</strong><small>读 + 写合计</small></div>
  </div>

  <div class="media-list">
   <article v-for="disk in disks" :key="disk.id" class="medium" tabindex="0" @dblclick="open(disk)" @keydown.enter="open(disk)">
    <div class="medium-head">
     <span class="medium-mark" aria-hidden="true"><Icon :name="diskIcon(disk)" :size="22"/></span>
     <div class="medium-id">
      <h3>{{disk.name}} <small>{{disk.kind}}</small></h3>
      <p>{{disk.model||'型号不可用'}}</p>
     </div>
     <span class="tag muted">{{disk.removable?'可移动':disk.interface}}</span>
    </div>

    <div class="medium-size">
     <b class="mono">{{bytes(disk.capacity)}}</b>
     <code>{{disk.device}}</code>
    </div>
    <div class="meter"><i :style="{width:used(disk)+'%'}"></i></div>
    <div class="between">
     <span class="hint">{{disk.mount?(disk.spaceAvailable?`${bytes(disk.used)} 已用 / ${bytes(disk.total)}`:'文件系统空间不可用'):'尚无可访问挂载点'}}</span>
     <b class="mono pct">{{disk.spaceAvailable?used(disk).toFixed(0)+'%':'—'}}</b>
    </div>
    <p v-if="disk.mount" class="hint primary-fs">以上占用：主挂载点 <code>{{disk.mount}}</code> 的文件系统</p>

    <div class="medium-io">
     <span>读取 <b class="mono">{{bytes(disk.readBps)}}/s</b></span>
     <span>写入 <b class="mono">{{bytes(disk.writeBps)}}/s</b></span>
    </div>

    <div class="partition-short">
     <button v-for="part in disk.partitions" :key="part.device" type="button" class="part-btn" :disabled="!part.mounts.length" :title="part.mounts.length?('打开 '+part.mounts[0]):'未挂载'" @click.stop="part.mounts[0]&&emit('browse',part.mounts[0])">
      <span class="part-name"><code>{{part.label||part.name}}</code></span>
      <small>{{part.mounts[0]||'未挂载'}} · {{bytes(part.capacity)}}</small>
     </button>
     <span v-if="!disk.partitions.length" class="hint">未检测到分区或挂载</span>
    </div>

    <div class="medium-foot">
     <button type="button" class="btn ghost sm" @click.stop="selectedId=disk.id">介质详情 →</button>
     <button type="button" class="btn sm" :disabled="!disk.mount&&!disk.partitions?.some((p:any)=>p.mounts.length)" @click.stop="open(disk)">打开文件</button>
    </div>
   </article>
  </div>

  <div v-if="!disks.length" class="empty">未检测到宿主存储介质。</div>
  <p class="page-hint">容量按实际介质与文件系统分别展示；同一分区的绑定挂载不会计作新盘。USB 等介质接入后可重新扫描。文件操作遵循 dev-lxh 的访问权限。</p>

  <div v-if="selected" class="modal-backdrop" @click.self="selectedId=''">
   <section class="modal medium-modal">
    <div class="modal-head">
     <div>
      <h2>{{selected.name}} · 介质详情</h2>
      <p class="hint mono">{{selected.device}}</p>
     </div>
     <button type="button" class="icon-button" aria-label="关闭" @click="selectedId=''">×</button>
    </div>

    <dl class="detail-list">
     <div v-for="[name,value] in [['介质类型',selected.kind],['型号',selected.model],['厂商',selected.manufacturer],['序列 / CID',selected.serial],['固件版本',selected.firmware],['接口',selected.interface],['总线 / 协商速率',selected.busMode],['介质容量',bytes(selected.capacity)],['逻辑扇区',selected.logicalBlockBytes?bytes(selected.logicalBlockBytes):null],['物理扇区',selected.physicalBlockBytes?bytes(selected.physicalBlockBytes):null],['可移动',selected.removable?'是':'否'],['介质只读',selected.readOnly?'是':'否'],['旋转介质',selected.rotational?'是':'否'],['累计读取（本次启动）',bytes(selected.readBytes)],['累计写入（本次启动）',bytes(selected.writtenBytes)]]" :key="String(name)">
      <dt>{{name}}</dt>
      <dd>{{value||'驱动未提供'}}</dd>
     </div>
    </dl>

    <h3 class="subheading">分区与挂载点</h3>
    <div class="table-wrap">
     <table class="ops-table">
      <thead><tr><th>分区</th><th>文件系统 / 标签</th><th class="num">容量 / 可用</th><th>挂载点</th></tr></thead>
      <tbody>
       <tr v-for="part in selected.partitions" :key="part.device">
        <td><code class="mono">{{part.device}}</code><small v-if="part.readOnly" class="sub">只读</small></td>
        <td>{{part.filesystem||'未识别'}}<small class="sub">{{part.label||'无标签'}}</small><code class="sub mono">{{part.uuid||''}}</code></td>
        <td class="num">{{bytes(part.capacity)}}<small class="sub">{{part.mounts.length?(part.spaceAvailable?bytes(part.available)+' 可用':'空间不可用'):'未挂载'}}</small></td>
        <td>
         <button v-for="mount in part.mounts" :key="mount" type="button" class="mount-link" @click="emit('browse',mount);selectedId=''">{{mount}} →</button>
         <span v-if="!part.mounts.length" class="hint">未挂载</span>
        </td>
       </tr>
      </tbody>
     </table>
    </div>
    <div class="modal-foot">
     <button type="button" class="btn" @click="selectedId=''">关闭</button>
    </div>
   </section>
  </div>
 </section>
</template>

<style scoped>
/* 介质以紧凑清单呈现：容量与速率为等宽数字主角，不再套大卡片。 */
.storage-panel{display:flex;flex-direction:column;gap:12px;min-width:0}
.section-bar{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}
.section-bar h2{font-size:14px;font-weight:600}
.section-bar .hint{margin-top:2px}
.section-actions{display:flex;align-items:center;gap:8px}
.count{font-family:var(--mono);font-variant-numeric:tabular-nums;font-size:13px;color:var(--muted);font-weight:500;margin-left:2px}
.hint{font-size:12px;color:var(--muted);line-height:1.5}
.mono{font-family:var(--mono);font-variant-numeric:tabular-nums}
.media-metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border:1px solid var(--line);border-radius:6px;background:var(--surface);overflow:hidden}
.media-metrics>div{display:flex;flex-direction:column;gap:4px;padding:14px 16px;min-width:0}
.media-metrics>div+div{border-left:1px solid var(--line)}
.media-metrics span{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)}
.media-metrics strong{font-size:22px;font-weight:600;letter-spacing:-.02em;color:var(--ink)}
.media-metrics small{font-size:11px;color:var(--faint)}
.media-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:12px}
.medium{display:flex;flex-direction:column;gap:8px;border:1px solid var(--line);border-radius:6px;background:var(--surface);padding:12px 14px;min-width:0}
.medium:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.medium-head{display:flex;align-items:flex-start;gap:8px}
.medium-mark{display:grid;place-items:center;width:30px;height:30px;flex:none;border:1px solid var(--line);border-radius:4px;background:var(--canvas);color:var(--ink-2)}
.medium-id{flex:1;min-width:0}
.medium-id h3{font-size:13px;font-weight:600;color:var(--ink);overflow-wrap:anywhere}
.medium-id h3 small{font-size:12px;font-weight:400;color:var(--muted);margin-left:4px}
.medium-id p{font-size:12px;color:var(--muted);margin-top:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.medium-size{display:flex;align-items:baseline;justify-content:space-between;gap:10px;min-width:0}
.medium-size b{font-size:20px;line-height:1.2;font-weight:500;color:var(--ink)}
.medium-size code{font-family:var(--mono);font-size:12px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.meter{height:4px;background:var(--line-soft);border-radius:2px;overflow:hidden}
.meter>i{display:block;height:100%;background:var(--accent);border-radius:2px}
.between{display:flex;align-items:baseline;justify-content:space-between;gap:10px;min-width:0}
.between .hint{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pct{font-size:12px;color:var(--ink-2)}
.primary-fs{font-size:12px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.primary-fs code{font-family:var(--mono);color:var(--ink-2)}
.medium-io{display:flex;gap:14px;font-size:12px;color:var(--muted);border-top:1px solid var(--line-soft);padding-top:7px;flex-wrap:wrap}
.medium-io b{font-weight:500;color:var(--ink-2)}
.partition-short{display:flex;flex-direction:column;gap:4px}
.part-btn{display:flex;align-items:baseline;justify-content:space-between;gap:8px;border:1px solid var(--line-soft);border-radius:4px;background:var(--canvas);padding:5px 8px;text-align:left;min-width:0}
.part-btn:hover:not(:disabled){border-color:var(--accent)}
.part-btn:disabled{cursor:default;opacity:.75}
.part-name{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.part-name code{font-family:var(--mono);font-size:12px;color:var(--ink-2)}
.part-btn small{font-size:12px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:none;max-width:55%}
.medium-foot{display:flex;align-items:center;justify-content:space-between;gap:8px;border-top:1px solid var(--line-soft);padding-top:8px;margin-top:auto}
.empty{border:1px dashed var(--line);border-radius:4px;padding:24px 16px;text-align:center;font-size:12px;color:var(--muted);background:var(--surface)}
.page-hint{font-size:12px;color:var(--muted);line-height:1.6}
.modal-backdrop{position:fixed;inset:0;z-index:70;display:flex;align-items:center;justify-content:center;padding:20px;background:color-mix(in srgb,var(--ink) 55%,transparent)}
.modal{display:flex;flex-direction:column;width:min(680px,100%);max-height:90vh;overflow:auto;background:var(--surface);border:1px solid var(--line);border-radius:6px;box-shadow:0 10px 30px rgba(19,25,28,.14)}
.modal-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;padding:12px 16px;border-bottom:1px solid var(--line)}
.modal-head h2{font-size:14px;font-weight:600}
.modal-head .hint{margin-top:2px}
.detail-list{display:flex;flex-direction:column;gap:0;padding:4px 16px 8px;margin:0}
.detail-list>div{display:flex;align-items:baseline;justify-content:space-between;gap:16px;border-bottom:1px solid var(--line-soft);padding:6px 0;min-width:0}
.detail-list>div:last-child{border-bottom:0}
.detail-list dt{font-size:12px;color:var(--muted);flex:none}
.detail-list dd{font-size:12px;color:var(--ink-2);text-align:right;margin:0;overflow-wrap:anywhere;min-width:0}
.subheading{font-size:12px;font-weight:600;color:var(--ink-2);padding:8px 16px 6px;border-top:1px solid var(--line)}
.table-wrap{margin:0 16px;border:1px solid var(--line);border-radius:4px;overflow:auto}
.ops-table{width:100%;border-collapse:collapse;font-size:13px;color:var(--ink-2)}
.ops-table th{text-align:left;font-size:12px;font-weight:500;color:var(--muted);background:var(--surface);border-bottom:1px solid var(--line);padding:7px 10px;white-space:nowrap}
.ops-table td{padding:8px 10px;border-bottom:1px solid var(--line-soft);vertical-align:top;overflow-wrap:anywhere}
.ops-table tbody tr:last-child td{border-bottom:0}
.ops-table .num{text-align:right;white-space:nowrap}
.ops-table code{font-family:var(--mono);font-size:12px}
.sub{display:block;font-size:12px;color:var(--muted);margin-top:2px}
.mount-link{border:1px solid var(--line);border-radius:4px;background:var(--surface);padding:3px 7px;font-family:var(--mono);font-size:12px;color:var(--accent-deep);margin:0 4px 4px 0;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;display:inline-block}
.mount-link:hover{border-color:var(--accent);background:var(--accent-soft)}
.modal-foot{display:flex;justify-content:flex-end;gap:8px;padding:12px 16px;border-top:1px solid var(--line);margin-top:12px}
@media(max-width:1280px){.media-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.media-metrics>div:nth-child(3){border-left:0;border-top:1px solid var(--line)}.media-metrics>div:nth-child(4){border-top:1px solid var(--line)}.media-list{grid-template-columns:repeat(auto-fit,minmax(340px,1fr))}}
@media(max-width:820px){.media-metrics{grid-template-columns:1fr}.media-metrics>div+div{border-left:0;border-top:1px solid var(--line)}.media-list{grid-template-columns:1fr}}
</style>
