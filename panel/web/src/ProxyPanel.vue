<script setup lang="ts">
import Icon from './Icon.vue'
import {computed,onActivated,onBeforeUnmount,onDeactivated,onMounted,reactive,ref} from 'vue'
import {get,post,del,request} from './api'
import {subscriptionLink} from './proxy-links'

const props=defineProps<{readOnly?:boolean;role?:string}>()
const emit=defineEmits<{notify:[message:string,error?:boolean]}>()
const tab=ref('nodes'),status=ref<any>(null),nodes=ref<any>({items:[]}),profiles=ref<any>({items:[],activeId:''})
const error=ref(''),nodesError=ref(''),profilesError=ref(''),loading=ref(false),operationBusy=ref(false),nodeQuery=ref('')
const delays=ref<Record<string,{pending:boolean,delay:number|null,error:string}>>({}),batchBusy=ref(false),batchDone=ref(0),batchTotal=ref(0)
const importOpen=ref(false),importBusy=ref(false),importError=ref(''),importFile=ref<HTMLInputElement|null>(null),importMode=ref('url'),importForm=reactive({name:'',url:'',source:'',filename:''})
const renameItem=ref<any>(null),renameName=ref(''),renameError=ref('')
const quickLink=ref(''),quickError=ref(''),quickInput=ref<HTMLInputElement|null>(null)
const envInfo=ref<{enabled?:boolean,path?:string,text?:string}|null>(null),envError=ref(''),copyBusy=ref(false)
let active=true,timer:ReturnType<typeof setInterval>|undefined,lastNodes=0,lastProfiles=0,delayAbort:AbortController|null=null,disposed=false
const busy=computed(()=>operationBusy.value||importBusy.value)
const visibleNodes=computed(()=>(nodes.value.items||[]).filter((n:any)=>!nodeQuery.value||n.name.toLowerCase().includes(nodeQuery.value.toLowerCase())))
const selectedName=computed(()=>nodes.value.selected||(nodes.value.items||[]).find((n:any)=>n.selected)?.name||'尚未选择')
const manualAvailable=computed(()=>nodes.value.manualAvailable===true)
const versionText=computed(()=>String(status.value?.version||'').replace(/^mihomo\s*/i,'').trim())
const envLines=computed(()=>String(envInfo.value?.text||'').split(/\r?\n/).map(line=>line.trim()).filter(Boolean))
const modes=[{value:'rule',name:'规则',detail:'按订阅规则分流'},{value:'global',name:'全局',detail:'统一使用代理出口'},{value:'direct',name:'直连',detail:'直接访问目标地址'}]
function denyTitle(extra?:string){return props.readOnly?'只读账号：仅可查看数据':extra}
function message(e:any){return e?.message||String(e)}
function notify(value:string,bad=false){emit('notify',value,bad);if(bad)error.value=value}
function bytes(value:any){if(typeof value!=='number'||!Number.isFinite(value))return '—';if(!value)return '0 B';const units=['B','KiB','MiB','GiB','TiB'],i=Math.min(4,Math.max(0,Math.floor(Math.log(Math.abs(value))/Math.log(1024))));return(value/1024**i).toFixed(i?1:0)+' '+units[i]}
function date(value:any){if(!value)return '未提供';const d=new Date(typeof value==='number'?value*1000:value);return Number.isNaN(d.getTime())?'未提供':d.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})}
function used(profile:any){return Number(profile.usage?.upload||0)+Number(profile.usage?.download||0)}
function usedPercent(profile:any){const total=Number(profile.usage?.total||0);return total?Math.max(0,Math.min(100,used(profile)/total*100)):0}
function expired(profile:any){return profile.usage?.expire>0&&profile.usage.expire*1000<Date.now()}
function latency(node:any){const local=delays.value[node.name];return local?.pending?'测试中':local?.error?'超时 / 失败':typeof local?.delay==='number'?local.delay+' ms':typeof node.delay==='number'?node.delay+' ms':node.alive===false?'不可达':'未测试'}
function latencyClass(node:any){const local=delays.value[node.name];if(local?.error||node.alive===false)return 'bad';const value=local?.delay??node.delay;if(typeof value!=='number')return 'idle';return value<200?'fast':value<500?'medium':'slow'}
async function loadStatus(){try{status.value=await get('/proxy');if(!status.value.available)throw new Error(status.value.error||'代理管理接口不可用');error.value=''}catch(e){error.value=message(e)}}
async function loadNodes(){try{nodes.value=await get('/proxy/nodes');nodesError.value='';lastNodes=Date.now()}catch(e){nodesError.value=message(e)}}
async function loadProfiles(){try{profiles.value=await get('/proxy/profiles');profilesError.value='';lastProfiles=Date.now()}catch(e){profilesError.value=message(e)}}
async function loadEnv(){
 if(!status.value?.systemProxy){envInfo.value=null;envError.value='';return}
 try{envInfo.value=await get('/proxy/env');envError.value=''}catch(e){envInfo.value=null;envError.value=message(e)}
}
async function refresh(){if(loading.value)return;loading.value=true;try{await loadStatus();await loadEnv();await(tab.value==='subscriptions'?loadProfiles():loadNodes())}finally{loading.value=false}}
async function changeTab(next:string){tab.value=next;await refresh()}
async function action(kind:string,value?:any){operationBusy.value=true;try{await post('/proxy/action',{action:kind,value});notify('代理设置已更新');await loadStatus();if(kind==='system-proxy')await loadEnv();if(tab.value==='nodes')await loadNodes()}catch(e){notify(message(e),true);await loadStatus()}finally{operationBusy.value=false}}
async function selectNode(node:any){if(props.readOnly||!node.selectable||!manualAvailable.value)return;operationBusy.value=true;try{nodes.value=await post('/proxy/nodes/select',{node:node.name});notify('当前出口已切换为 '+node.name);await loadStatus()}catch(e){notify(message(e),true)}finally{operationBusy.value=false}}
async function testOne(node:any,signal?:AbortSignal){delays.value[node.name]={pending:true,delay:null,error:''};try{const result=await request('/proxy/nodes/delay',{method:'POST',body:JSON.stringify({node:node.name}),signal});delays.value[node.name]={pending:false,delay:result.delay,error:''}}catch(e:any){delays.value[node.name]={pending:false,delay:null,error:e.name==='AbortError'?'已取消':message(e)}}}
async function testAll(){if(batchBusy.value)return;const queue=[...visibleNodes.value];if(!queue.length)return;batchBusy.value=true;batchDone.value=0;batchTotal.value=queue.length;delayAbort=new AbortController();const signal=delayAbort.signal;let index=0;async function worker(){while(index<queue.length&&!signal.aborted){const node=queue[index++];await testOne(node,signal);batchDone.value++}}try{await Promise.all([worker(),worker()])}finally{batchBusy.value=false;delayAbort=null}}
function cancelTests(){delayAbort?.abort()}
function openImport(mode:string){if(props.readOnly)return;Object.assign(importForm,{name:'',url:'',source:'',filename:''});importMode.value=mode;importError.value='';if(mode==='editor')importForm.source='mixed-port: 7890\nmode: rule\nproxies: []\nproxy-groups: []\nrules:\n  - MATCH,DIRECT\n';importOpen.value=true}
function closeImport(){if(importBusy.value)return;importOpen.value=false;Object.assign(importForm,{name:'',url:'',source:'',filename:''})}
function nameFromLink(){if(importForm.name.trim()||!importForm.url.trim())return;try{importForm.name=subscriptionLink(importForm.url).name}catch{/* Show validation on submission. */}}
async function pasteQuick(){quickInput.value?.focus();if(!window.isSecureContext||!navigator.clipboard?.readText){notify('当前连接请在输入框中手动粘贴：⌘V / Ctrl+V');return}try{quickLink.value=await navigator.clipboard.readText();quickError.value=''}catch{notify('浏览器未允许读取剪贴板，请手动粘贴：⌘V / Ctrl+V')}}
async function importQuick(){if(props.readOnly)return;quickError.value='';try{const parsed=subscriptionLink(quickLink.value);importBusy.value=true;profiles.value=await post('/proxy/profiles/import',parsed);quickLink.value='';notify('订阅档案已保存，点击档案“启用”以应用')}catch(e){quickError.value=message(e)}finally{importBusy.value=false}}
async function chooseImportFile(event:Event){const input=event.target as HTMLInputElement,file=input.files?.[0];input.value='';if(!file)return;if(file.size>8*1024*1024){importError.value='单个 YAML 文件不能超过 8 MiB';return}try{importForm.source=await file.text();importForm.filename=file.name;if(!importForm.name)importForm.name=file.name.replace(/\.ya?ml$/i,'');importError.value=''}catch(e){importError.value=message(e)}}
async function importProfile(){if(props.readOnly)return;importError.value='';try{const data:any={name:importForm.name.trim()};if(importMode.value==='url'){const parsed=subscriptionLink(importForm.url);data.url=parsed.url;if(!data.name)data.name=parsed.name}else{if(!importForm.source.trim())throw new Error('请选择或填写 YAML 配置');if(new TextEncoder().encode(importForm.source).length>8*1024*1024)throw new Error('YAML 配置不能超过 8 MiB');data.source=importForm.source}if(!data.name)throw new Error('请输入订阅名称');if(Array.from(data.name).length>80)throw new Error('订阅名称不能超过 80 个字符');importBusy.value=true;profiles.value=await post('/proxy/profiles/import',data);importBusy.value=false;closeImport();notify('订阅档案已保存，点击档案“启用”以应用')}catch(e){importError.value=message(e)}finally{importBusy.value=false}}
async function profileAction(profile:any,kind:string){if(props.readOnly)return;if(kind==='delete'&&(!confirm(`删除订阅档案“${profile.name}”？当前启用的档案不会被删除。`)))return;operationBusy.value=true;try{profiles.value=kind==='delete'?await del(`/proxy/profiles/${encodeURIComponent(profile.id)}`):await post(`/proxy/profiles/${encodeURIComponent(profile.id)}/${kind}`,{});notify(kind==='activate'?'订阅已启用':kind==='update'?'订阅已更新':'订阅档案已删除');await loadStatus();if(kind==='activate')await loadNodes()}catch(e){notify(message(e),true)}finally{operationBusy.value=false}}
async function rename(){if(props.readOnly||!renameItem.value)return;renameError.value='';if(!renameName.value.trim()){renameError.value='名称不能为空';return}operationBusy.value=true;try{profiles.value=await post(`/proxy/profiles/${encodeURIComponent(renameItem.value.id)}/rename`,{name:renameName.value.trim()});renameItem.value=null;notify('订阅名称已更新')}catch(e){renameError.value=message(e)}finally{operationBusy.value=false}}
function fallbackCopy(text:string){const area=document.createElement('textarea');area.value=text;area.setAttribute('readonly','');area.style.position='fixed';area.style.top='-100vh';area.style.opacity='0';document.body.appendChild(area);let copied=false;try{area.focus();area.select();copied=document.execCommand('copy')}finally{document.body.removeChild(area)}if(!copied)throw new Error('浏览器未允许写入剪贴板，请手动选择文本复制')}
async function copyEnv(){const text=String(envInfo.value?.text||'').trim();if(!text){notify('系统代理未开启，暂无可复制的环境变量',true);return}copyBusy.value=true;try{if(navigator.clipboard?.writeText){try{await navigator.clipboard.writeText(text)}catch{fallbackCopy(text)}}else fallbackCopy(text);emit('notify','环境变量已复制到剪贴板',false)}catch(e){notify(message(e),true)}finally{copyBusy.value=false}}
function resume(){active=true;if(!timer)timer=setInterval(()=>{if(!active||disposed||document.hidden||busy.value||batchBusy.value||loading.value)return;void loadStatus();if(tab.value==='nodes'&&Date.now()-lastNodes>10000)void loadNodes();if(tab.value==='subscriptions'&&Date.now()-lastProfiles>15000)void loadProfiles()},5000)}
function pause(){active=false}
onMounted(()=>{void refresh();resume()});onActivated(resume);onDeactivated(pause)
onBeforeUnmount(()=>{disposed=true;if(timer)clearInterval(timer);delayAbort?.abort();quickLink.value='';Object.assign(importForm,{url:'',source:''})})
defineExpose({refresh,isBusy:busy,beforeLeave:()=>true})
</script>

<template>
 <section class="proxy-panel" :class="{'read-only':readOnly}">
  <div v-if="error" class="notice danger">
   <span>{{error}}</span>
   <button type="button" class="btn sm" @click="refresh">重试</button>
  </div>

  <article class="card panel-head">
   <div class="panel-id">
    <span class="mark" aria-hidden="true">M</span>
    <div>
     <h2>Mihomo <small v-if="versionText" class="mono">{{versionText}}</small></h2>
     <p>开发板上的代理服务</p>
    </div>
   </div>
   <div class="head-actions">
    <span v-if="readOnly" class="tag warn">只读</span>
    <span class="tag" :class="status?.running?'ok':'muted'"><i class="dot" :class="{offline:!status?.running}"></i>{{status?.running?'运行中':'未运行 / 不可用'}}</span>
    <button v-if="!status?.running" type="button" class="btn primary" :disabled="busy||!status?.available||readOnly" :title="denyTitle()" @click="action('start')">启动服务</button>
    <button v-else type="button" class="btn" :disabled="busy||readOnly" :title="denyTitle()" @click="action('stop')">停止服务</button>
    <button type="button" class="btn" :disabled="busy||!status?.available||readOnly" :title="denyTitle()" @click="action('restart')">重启</button>
    <button type="button" class="icon-button" :disabled="loading" title="刷新" aria-label="刷新" @click="refresh"><Icon name="refresh" :size="15"/></button>
   </div>
  </article>

  <div class="toolbar">
   <div class="tabs" role="tablist" aria-label="代理分页">
    <button v-for="item in [['nodes','节点'],['subscriptions','订阅'],['settings','设置']]" :key="item[0]" type="button" role="tab" :class="{active:tab===item[0]}" :aria-selected="tab===item[0]" @click="changeTab(item[0])">{{item[1]}}</button>
   </div>
   <span v-if="tab==='nodes'" class="toolbar-note">当前出口 <b class="mono">{{selectedName}}</b></span>
   <span v-else-if="tab==='subscriptions'" class="toolbar-note"><b class="mono">{{profiles.items?.length||0}}</b> / {{profiles.maxProfiles||20}} 个档案</span>
  </div>

  <template v-if="tab==='nodes'">
   <div v-if="nodesError" class="notice danger"><span>{{nodesError}}</span></div>
   <div class="toolbar section-toolbar">
    <div class="toolbar-title">
     <h2>选择节点</h2>
     <p class="hint">{{nodes.note||'选择当前主要代理出口；规则模式保留订阅中的分流规则。'}}</p>
    </div>
    <div class="toolbar-tools">
     <input v-model="nodeQuery" class="input" placeholder="搜索节点名称" aria-label="搜索节点">
     <button v-if="!batchBusy" type="button" class="btn" :disabled="!visibleNodes.length||busy" @click="testAll">测试延迟</button>
     <button v-else type="button" class="btn" @click="cancelTests">停止测试 <span class="mono">{{batchDone}} / {{batchTotal}}</span></button>
     <button type="button" class="btn" :disabled="loading||batchBusy" @click="loadNodes"><Icon name="refresh" :size="14"/>刷新节点</button>
    </div>
   </div>
   <div v-if="!manualAvailable&&nodes.items?.length" class="notice">当前配置没有可手动选择的出口。你仍可测试节点延迟，或在订阅中启用支持手动选择的配置。</div>
   <div class="node-grid">
    <div v-for="node in visibleNodes" :key="node.name" class="node-cell" :class="{selected:node.selected||nodes.selected===node.name,unavailable:node.alive===false}">
     <button type="button" class="node-main" :disabled="busy||!manualAvailable||!node.selectable||readOnly" :title="denyTitle(manualAvailable&&node.selectable?undefined:'当前配置不支持手动选择出口')" @click="selectNode(node)">
      <b class="node-name">{{node.name}}</b>
      <span class="node-type">{{node.type||'代理节点'}}</span>
      <span v-if="node.selected||nodes.selected===node.name" class="node-check" aria-label="当前出口">✓</span>
     </button>
     <div class="node-foot">
      <span class="latency" :class="latencyClass(node)"><i class="lat-dot" aria-hidden="true"></i>{{latency(node)}}</span>
      <button type="button" class="btn ghost sm" :disabled="batchBusy||delays[node.name]?.pending||!status?.running" @click="testOne(node)">{{delays[node.name]?.pending?'正在测试':'测速'}}</button>
     </div>
    </div>
   </div>
   <div v-if="!visibleNodes.length" class="empty">{{!status?.running?'服务未运行，启动后可读取节点。':nodesError?'节点暂时不可用。':nodeQuery?'没有匹配的节点。':'当前配置没有可用节点。'}}</div>
  </template>

  <template v-if="tab==='subscriptions'">
   <div v-if="profilesError" class="notice danger"><span>{{profilesError}}</span></div>
   <article class="card import-card">
    <div class="card-head">
     <div>
      <h2>订阅管理</h2>
      <p class="hint">粘贴订阅或 Clash 导入链接，保存为独立档案后启用。</p>
     </div>
     <div class="head-actions">
      <button type="button" class="btn" :disabled="busy||readOnly" :title="denyTitle()" @click="openImport('url')">＋ 添加订阅</button>
      <button type="button" class="btn" :disabled="busy||readOnly" :title="denyTitle()" @click="openImport('file')">导入文件</button>
      <button type="button" class="btn" :disabled="busy||readOnly" :title="denyTitle()" @click="openImport('editor')">新建 YAML</button>
     </div>
    </div>
    <form class="quick-import" @submit.prevent="importQuick">
     <fieldset class="ro-guard" :disabled="readOnly">
     <input ref="quickInput" v-model="quickLink" class="input" required placeholder="输入订阅链接，或 clash://install-config…" aria-label="订阅链接" autocomplete="off" spellcheck="false" :disabled="busy||readOnly">
     <button type="button" class="btn sm" :disabled="busy" @click="pasteQuick" title="从剪贴板粘贴（HTTP 下请手动粘贴）">粘贴</button>
     <button class="btn primary" :disabled="busy||readOnly||!quickLink.trim()" :title="denyTitle()">{{importBusy?'正在导入…':'导入'}}</button>
    </fieldset>
    </form>
    <div v-if="quickError" class="notice danger" role="alert"><span>{{quickError}}</span></div>
    <p class="hint">名称自动取导入链接中的名称或供应商主机名，保存后可重命名；启用后应用配置。</p>
   </article>

   <div class="sub-grid">
    <article v-for="profile in profiles.items||[]" :key="profile.id" class="card sub-item" :class="{active:profile.id===profiles.activeId,expired:expired(profile)}">
     <div class="sub-head">
      <div class="sub-title">
       <h3>{{profile.name}}</h3>
       <p class="hint">{{profile.kind==='url'?(profile.sourceHost||'远程订阅'):'本地 YAML 配置'}}</p>
      </div>
      <span v-if="profile.id===profiles.activeId" class="tag ok">使用中</span>
      <span v-else class="tag muted">{{profile.kind==='url'?'订阅':'文件'}}</span>
      <span v-if="expired(profile)" class="tag danger">已到期</span>
     </div>
     <div v-if="profile.usage?.total>0" class="sub-usage">
      <div class="kv-row"><span>已用 / 总量</span><b class="mono">{{bytes(used(profile))}} / {{bytes(profile.usage.total)}}</b></div>
      <div class="meter"><i :style="{width:usedPercent(profile)+'%'}"></i></div>
     </div>
     <div v-else class="sub-usage"><div class="kv-row"><span>流量</span><span class="muted">未提供用量信息</span></div></div>
     <div class="sub-meta">
      <div class="kv-row"><span>节点</span><b class="mono">{{profile.nodeCount??'—'}}</b></div>
      <div class="kv-row"><span>到期</span><b :class="{expired:expired(profile)}">{{profile.usage?.expire?((expired(profile)?'已到期 ':'到期 ')+date(profile.usage.expire)):'未提供'}}</b></div>
      <div class="kv-row"><span>更新</span><b class="mono">{{date(profile.updatedAt)}}</b></div>
     </div>
     <div class="sub-actions">
      <button type="button" class="btn sm primary" :disabled="busy||readOnly||profile.id===profiles.activeId" :title="denyTitle()" @click="profileAction(profile,'activate')">{{profile.id===profiles.activeId?'当前配置':'启用'}}</button>
      <button type="button" class="btn sm" :disabled="busy||readOnly||profile.kind!=='url'" :title="denyTitle(profile.kind==='url'?'更新此订阅':'本地文件没有远程订阅地址')" @click="profileAction(profile,'update')"><Icon name="refresh" :size="13"/>更新</button>
      <button type="button" class="btn sm" :disabled="busy||readOnly" :title="denyTitle()" @click="renameItem=profile;renameName=profile.name;renameError=''">重命名</button>
      <button type="button" class="btn sm danger" :disabled="busy||readOnly||profile.id===profiles.activeId" :title="denyTitle(profile.id===profiles.activeId?'先切换到其他配置再删除':'删除档案')" @click="profileAction(profile,'delete')">删除</button>
     </div>
    </article>
    <button type="button" class="new-sub" :disabled="busy||readOnly" :title="denyTitle()" @click="openImport('url')">
     <span aria-hidden="true">＋</span>
     <b>添加订阅</b>
     <small>订阅链接 / YAML 配置</small>
    </button>
   </div>
   <p class="page-hint">订阅档案保存在开发板的私有配置目录，无需数据库。链接及节点凭据不会显示在订阅卡片中。</p>
  </template>

  <template v-if="tab==='settings'">
   <div class="settings-grid">
    <article class="card">
     <div class="card-head"><h2>运行模式</h2></div>
     <div class="card-body">
      <div class="mode-list">
       <button v-for="mode in modes" :key="mode.value" type="button" class="mode-btn" :class="{selected:status?.mode===mode.value}" :disabled="busy||!status?.available||readOnly" :title="denyTitle()" @click="action('mode',mode.value)">
        <span class="mode-name">{{mode.name}}</span>
        <small>{{mode.detail}}</small>
        <i v-if="status?.mode===mode.value" aria-hidden="true">✓</i>
       </button>
      </div>
     </div>
    </article>

    <article class="card">
     <div class="card-head"><h2>代理与启动</h2></div>
     <div class="card-body switch-list">
      <div class="switch-row">
       <div class="switch-text"><b>系统代理</b><small>板端用户环境与支持代理的程序</small></div>
       <input class="switch" type="checkbox" role="switch" aria-label="系统代理" :checked="!!status?.systemProxy" :disabled="busy||!status?.available||readOnly" :title="denyTitle()" @change="action('system-proxy',($event.target as HTMLInputElement).checked)">
      </div>

      <div class="env-block">
       <template v-if="status?.systemProxy">
        <div class="env-head">
         <div>
          <b>终端环境变量</b>
          <p class="hint">这些变量写入 <code>{{envInfo?.path||'/etc/profile.d/rk5b-clash-proxy.sh'}}</code>，新开终端生效。</p>
         </div>
         <button type="button" class="btn sm" :disabled="copyBusy||!envLines.length" @click="copyEnv">{{copyBusy?'复制中…':'复制环境变量'}}</button>
        </div>
        <div v-if="envLines.length" class="env-lines" aria-label="终端代理环境变量">
         <code v-for="(line,i) in envLines" :key="i">{{line}}</code>
        </div>
        <p v-else class="hint">{{envError||'尚未读取到环境变量，请稍后刷新。'}}</p>
       </template>
       <p v-else class="hint env-off">开启系统代理后可复制终端环境变量。</p>
      </div>

      <div class="switch-row">
       <div class="switch-text"><b>允许 LAN</b><small>允许局域网设备访问代理端口</small></div>
       <input class="switch" type="checkbox" role="switch" aria-label="允许 LAN" :checked="!!status?.lan" :disabled="busy||!status?.available||readOnly" :title="denyTitle()" @change="action('lan',($event.target as HTMLInputElement).checked)">
      </div>
      <div class="switch-row">
       <div class="switch-text"><b>开机自启</b><small>由宿主 systemd 管理</small></div>
       <input class="switch" type="checkbox" role="switch" aria-label="开机自启" :checked="!!status?.autostart" :disabled="busy||!status?.available||readOnly" :title="denyTitle()" @change="action('autostart',($event.target as HTMLInputElement).checked)">
      </div>
      <div class="switch-row">
       <div class="switch-text"><b>TUN</b><small>网页提供关闭；开启使用管理电脑 CLI 验证</small></div>
       <input class="switch" type="checkbox" role="switch" aria-label="TUN" :checked="!!status?.tun" :disabled="busy||!status?.available||!status?.tun||readOnly" :title="denyTitle()" @change="action('tun',false)">
      </div>
     </div>
    </article>
   </div>
   <p class="page-hint">系统代理不自动覆盖所有已有进程和 Docker 容器。TUN 开启保留外部新 SSH 验证及 90 秒自动回退。</p>
  </template>

  <div v-if="importOpen" class="modal-backdrop" @click.self="closeImport">
   <section class="modal profile-modal">
    <div class="card-head">
     <h2>{{importMode==='url'?'添加订阅':importMode==='file'?'导入 YAML 配置':'新建 YAML 配置'}}</h2>
     <button type="button" class="icon-button" :disabled="importBusy" aria-label="关闭" @click="closeImport">×</button>
    </div>
    <form @submit.prevent="importProfile">
     <fieldset class="ro-guard" :disabled="readOnly">
     <div class="profile-form">
      <div v-if="importError" class="notice danger"><span>{{importError}}</span></div>
      <label class="field">名称<input v-model="importForm.name" class="input" :required="importMode!=='url'" maxlength="80" placeholder="例如 我的订阅（链接可自动命名）" autocomplete="off" :disabled="importBusy"></label>
      <label v-if="importMode==='url'" class="field">订阅链接
       <input v-model="importForm.url" class="input" @blur="nameFromLink" type="text" required placeholder="粘贴 HTTP(S) 或 Clash 导入链接" autocomplete="off" spellcheck="false" :disabled="importBusy">
       <small>保存后仅显示供应商主机名，完整链接由开发板私有保存。</small>
      </label>
      <template v-else>
       <input ref="importFile" type="file" class="hidden" accept=".yaml,.yml,text/yaml,application/yaml" @change="chooseImportFile">
       <button v-if="importMode==='file'" type="button" class="btn" :disabled="importBusy" @click="importFile?.click()"><Icon name="file" :size="14"/>{{importForm.filename||'选择 YAML 文件（≤8 MiB）'}}</button>
       <label class="field">{{importMode==='file'?'预览 / 编辑 YAML':'YAML 内容'}}<textarea v-model="importForm.source" class="input yaml-editor" rows="13" spellcheck="false" :disabled="importBusy" required></textarea></label>
      </template>
      <p class="hint">导入会先校验并保存为独立档案，当前配置保持运行；点击档案“启用”后应用。</p>
     </div>
     <div class="profile-form-foot">
      <button type="button" class="btn" :disabled="importBusy" @click="closeImport">取消</button>
      <button class="btn primary" :disabled="importBusy||readOnly">{{importBusy?'正在获取并校验…':'保存档案'}}</button>
     </div>
    </fieldset>
    </form>
   </section>
  </div>

  <div v-if="renameItem" class="modal-backdrop" @click.self="!busy&&(renameItem=null)">
   <form class="modal rename-modal" @submit.prevent="rename">
    <div class="card-head">
     <h2>重命名订阅</h2>
     <button type="button" class="icon-button" aria-label="关闭" @click="renameItem=null">×</button>
    </div>
    <div class="profile-form">
     <div v-if="renameError" class="notice danger"><span>{{renameError}}</span></div>
     <label class="field">名称<input v-model="renameName" class="input" required maxlength="80" :disabled="busy"></label>
    </div>
    <div class="profile-form-foot">
     <button type="button" class="btn" :disabled="busy" @click="renameItem=null">取消</button>
     <button class="btn primary" :disabled="busy||readOnly" :title="denyTitle()">保存名称</button>
    </div>
   </form>
  </div>
 </section>
</template>

<style scoped>
/* 结构：细线分区 + 等宽数字；颜色/字体全部取 styles.css 的 token。 */
.proxy-panel{display:flex;flex-direction:column;gap:16px;min-width:0}
.panel-head{display:flex;align-items:center;gap:16px;padding:14px 16px;flex-wrap:wrap}
.panel-id{display:flex;align-items:center;gap:12px;min-width:0}
.mark{display:grid;place-items:center;width:34px;height:34px;border:1px solid var(--line);border-radius:6px;background:var(--surface);color:var(--accent);font-family:var(--mono);font-size:16px;font-weight:600;flex:none}
.panel-head h2{font-size:15px;line-height:1.3}
.panel-head p{font-size:12px;color:var(--muted);margin-top:2px}
.head-actions{display:flex;align-items:center;gap:8px;margin-left:auto;flex-wrap:wrap}
.dot{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--ok);margin-right:6px;vertical-align:middle;flex:none}
.dot.offline{background:var(--faint)}
.toolbar{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;border-bottom:1px solid var(--line);padding-bottom:0}
.tabs{display:flex;gap:2px;min-width:0;overflow:auto}
.tabs button{display:inline-flex;align-items:center;gap:6px;padding:8px 10px;font-size:13px;color:var(--muted);border-bottom:2px solid transparent;white-space:nowrap}
.tabs button:hover:not(:disabled){color:var(--ink-2)}
.tabs button.active{color:var(--ink);border-bottom-color:var(--accent);font-weight:500}
.toolbar-note{font-size:12px;color:var(--muted);padding-bottom:8px}
.toolbar-note b{color:var(--ink);font-weight:600}
.section-toolbar{align-items:center;border-bottom:0;padding-bottom:0}
.toolbar-title h2{font-size:14px}
.toolbar-title .hint{font-size:12px;color:var(--muted);margin-top:3px;max-width:640px;line-height:1.5}
.toolbar-tools{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-left:auto}
.toolbar-tools .input{width:190px}
.hint{font-size:12px;color:var(--muted);line-height:1.5}
.notice{display:flex;align-items:center;gap:12px;justify-content:space-between;border:1px solid var(--line);border-left:2px solid var(--muted);border-radius:4px;background:var(--surface);padding:9px 12px;font-size:12px;color:var(--ink-2)}
.notice.danger{border-left-color:var(--danger);color:var(--danger);background:var(--danger-soft)}
.node-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.node-cell{display:flex;flex-direction:column;border:1px solid var(--line);border-radius:4px;background:var(--surface);min-width:0}
.node-cell.selected{border-color:var(--accent);box-shadow:inset 2px 0 0 var(--accent)}
.node-cell.unavailable{background:var(--canvas)}
.node-main{display:flex;flex-direction:column;align-items:flex-start;gap:4px;width:100%;padding:10px 12px 8px;text-align:left;position:relative}
.node-main:disabled{opacity:.86}
.node-name{font-size:13px;font-weight:600;color:var(--ink);line-height:1.4;word-break:break-word;padding-right:18px}
.node-type{font-size:12px;color:var(--muted)}
.node-check{position:absolute;top:9px;right:10px;color:var(--accent);font-size:12px}
.node-foot{display:flex;align-items:center;justify-content:space-between;gap:6px;border-top:1px solid var(--line-soft);padding:4px 8px 4px 12px;min-height:32px}
.latency{display:inline-flex;align-items:center;gap:6px;font-family:var(--mono);font-variant-numeric:tabular-nums;font-size:12px;color:var(--muted)}
.lat-dot{width:5px;height:5px;border-radius:50%;background:var(--faint);flex:none}
.latency.fast{color:var(--ok)}.latency.fast .lat-dot{background:var(--ok)}
.latency.medium{color:var(--warn)}.latency.medium .lat-dot{background:var(--warn)}
.latency.slow,.latency.bad{color:var(--danger)}.latency.slow .lat-dot,.latency.bad .lat-dot{background:var(--danger)}
.empty{border:1px dashed var(--line);border-radius:4px;padding:22px 16px;text-align:center;font-size:12px;color:var(--muted);background:var(--surface)}
.import-card{padding:0}
.import-card>.card-head{padding:12px 16px;border-bottom:1px solid var(--line)}
.import-card>.card-head .hint{margin-top:2px}
.quick-import{display:flex;gap:8px;padding:12px 16px 0}
.quick-import .input{flex:1;min-width:0}
.import-card>.notice{margin:10px 16px 0}
.import-card>.hint{padding:8px 16px 12px}
.sub-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.sub-item{display:flex;flex-direction:column;padding:12px 14px;gap:8px}
.sub-item.active{border-color:var(--accent)}
.sub-item.expired{border-color:var(--danger)}
.sub-head{display:flex;align-items:flex-start;gap:8px}
.sub-title{min-width:0;flex:1}
.sub-title h3{font-size:13px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sub-title .hint{margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sub-usage{display:flex;flex-direction:column;gap:5px}
.kv-row{display:flex;align-items:baseline;justify-content:space-between;gap:10px;font-size:12px;color:var(--muted);min-width:0}
.kv-row>b,.kv-row>code{font-weight:500;color:var(--ink-2);text-align:right;overflow-wrap:anywhere}
.mono{font-family:var(--mono);font-variant-numeric:tabular-nums}
.meter{height:4px;background:var(--line-soft);border-radius:2px;overflow:hidden}
.meter>i{display:block;height:100%;background:var(--accent);border-radius:2px}
.sub-meta{display:flex;flex-direction:column;gap:3px}
.sub-actions{display:flex;gap:6px;flex-wrap:wrap;border-top:1px solid var(--line-soft);padding-top:8px;margin-top:auto}
.new-sub{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;min-height:132px;border:1px dashed var(--line);border-radius:4px;background:var(--canvas);color:var(--muted)}
.new-sub:hover:not(:disabled){border-color:var(--accent);color:var(--accent)}
.new-sub b{font-size:13px;font-weight:500}
.new-sub small{font-size:12px}
.settings-grid{display:grid;grid-template-columns:minmax(0,.85fr) minmax(0,1.15fr);gap:12px;align-items:start}
.mode-list{display:flex;flex-direction:column;gap:6px}
.mode-btn{display:flex;align-items:center;gap:8px;border:1px solid var(--line);border-radius:4px;background:var(--surface);padding:8px 10px;text-align:left;font-size:13px;color:var(--ink)}
.mode-btn small{font-size:12px;color:var(--muted);margin-left:auto}
.mode-btn i{font-style:normal;color:var(--accent);font-size:12px}
.mode-btn.selected{border-color:var(--accent);background:var(--accent-soft)}
.mode-btn.selected small{color:var(--accent-deep)}
.switch-list{display:flex;flex-direction:column;gap:0}
.switch-row{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:10px 0;border-bottom:1px solid var(--line-soft)}
.switch-row:last-child{border-bottom:0}
.switch-text b{display:block;font-size:13px;font-weight:500;color:var(--ink)}
.switch-text small{font-size:12px;color:var(--muted)}
.switch:disabled{opacity:.55;cursor:not-allowed}
.env-block{border-left:2px solid var(--line);margin:2px 0 10px 0;padding:8px 0 8px 12px}
.env-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.env-head b{display:block;font-size:12px;font-weight:600;color:var(--ink-2)}
.env-head .hint{margin-top:2px}
.env-head code{font-family:var(--mono);font-size:12px;color:var(--accent-deep);word-break:break-all}
.env-lines{margin-top:8px;display:block;overflow:auto;max-height:calc(12px * 1.5 * 8 + 20px);border:1px solid var(--line);border-radius:4px;background:var(--canvas);padding:8px 10px}
.env-lines code{display:block;font-family:var(--mono);font-size:12px;line-height:1.5;color:var(--ink-2);white-space:pre;overflow-x:auto}
.env-off{margin:2px 0 10px}
.page-hint{font-size:12px;color:var(--muted);line-height:1.6}
.modal-backdrop{position:fixed;inset:0;z-index:70;display:flex;align-items:center;justify-content:center;padding:20px;background:color-mix(in srgb,var(--ink) 55%,transparent)}
.modal{width:min(560px,100%);max-height:90vh;overflow:auto;background:var(--surface);border:1px solid var(--line);border-radius:6px;box-shadow:0 10px 30px rgba(19,25,28,.14)}
.modal>.card-head{padding:12px 16px;border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;gap:12px}
.modal>.card-head h2{font-size:14px}
.ro-guard{border:0;margin:0;padding:0;min-width:0;display:contents}
.profile-form{display:flex;flex-direction:column;gap:10px;padding:12px 16px 16px}
.profile-form label.field{display:flex;flex-direction:column;gap:5px;font-size:12px;color:var(--muted)}
.profile-form .hint{font-size:12px;color:var(--muted)}
.yaml-editor{min-height:180px;font-family:var(--mono);font-size:12px;line-height:1.5}
.profile-form-foot{display:flex;align-items:center;justify-content:flex-end;gap:8px;border-top:1px solid var(--line);padding:10px 16px}
.read-only .mode-btn,.read-only .new-sub{cursor:not-allowed}
@media(max-width:1280px){.node-grid{grid-template-columns:repeat(3,minmax(0,1fr))}.sub-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:1000px){.settings-grid{grid-template-columns:1fr}.node-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.toolbar-tools .input{width:100%}}
@media(max-width:640px){.node-grid{grid-template-columns:1fr}.sub-grid{grid-template-columns:1fr}.quick-import{flex-wrap:wrap}.quick-import .input{flex-basis:100%}.panel-head{align-items:flex-start}.head-actions{width:100%;margin-left:0}}
/* styles.css 尚未提供 .input 类时，用 token 自补同等外观。 */
.input, textarea{height:32px;padding:0 10px;background:var(--surface);border:1px solid var(--line);border-radius:4px;font-size:13px;color:var(--ink);min-width:0}
textarea, textarea.input{height:auto;padding:7px 10px;line-height:1.5;resize:vertical}
.input:hover, textarea:hover{border-color:var(--ink-2)}
.input:focus-visible, textarea:focus-visible{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
</style>
