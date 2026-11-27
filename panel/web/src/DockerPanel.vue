<script setup lang="ts">
import {computed,onActivated,onBeforeUnmount,onDeactivated,onMounted,reactive,ref} from 'vue'
import {get,post,del,query} from './api'
import {contextTar,dockerStream,type DockerEvent} from './docker-stream'
import Icon from './Icon.vue'

const emit=defineEmits<{notify:[message:string,error?:boolean]}>()
const props=defineProps<{readOnly?:boolean}>()
const selectedId=ref('')
const current=computed(()=>containers.value.find((c:any)=>c.id===selectedId.value)||containers.value[0]||null)
function denyTitle(extra?:string){return props.readOnly?'只读账号：仅可查看数据':extra}
function stateLabel(state:string){const map:Record<string,string>={running:'运行中',exited:'已退出',created:'已创建',paused:'已暂停',restarting:'重启中',removing:'移除中',dead:'已终止'};return map[state]||state||'未知'}
const tab=ref('containers'),containers=ref<any[]>([]),images=ref<any[]>([]),networks=ref<any[]>([]),volumes=ref<any[]>([])
const error=ref(''),loading=ref(false),actionBusy=ref(false),imageInput=ref(''),logsName=ref(''),containerLogs=ref(''),inspectData=ref<any>(null)
const importInput=ref<HTMLInputElement|null>(null),contextInput=ref<HTMLInputElement|null>(null),folderInput=ref<HTMLInputElement|null>(null),dockerfileInput=ref<HTMLInputElement|null>(null)
const selectedImport=ref<File|null>(null),contextFile=ref<File|null>(null),contextFiles=ref<File[]>([]),dockerfile=ref<File|null>(null)
const buildSource=ref('archive'),build=reactive({tag:'',dockerfile:'Dockerfile',target:'',pull:false,nocache:false,args:''})
const streamBusy=ref(false),streamKind=ref(''),streamStatus=ref('idle'),streamLogs=ref<string[]>([]),streamMessage=ref(''),streamProgress=ref<number|null>(null)
let controller:AbortController|null=null,timer:ReturnType<typeof setInterval>|undefined,active=true
const busy=computed(()=>actionBusy.value||streamBusy.value)
const statusLabel=computed(()=>({idle:'等待操作',running:'正在执行',completed:'已完成',failed:'执行失败',canceled:'已中断'}[streamStatus.value]||streamStatus.value))
function notify(message:string,bad=false){emit('notify',message,bad);if(bad)error.value=message}
function message(e:any){return e?.message||String(e)}
function bytes(n:any){if(typeof n!=='number'||!Number.isFinite(n))return '—';if(!n)return '0 B';const u=['B','KiB','MiB','GiB','TiB'],i=Math.min(4,Math.floor(Math.log(Math.abs(n))/Math.log(1024)));return(n/1024**i).toFixed(i?1:0)+' '+u[i]}
function time(n:any){if(!n)return '—';return new Date(typeof n==='number'?n*1000:n).toLocaleString('zh-CN')}
function lines(value:string){return value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean)}
function pairs(value:string){const result:Record<string,string>={};for(const line of lines(value)){const at=line.indexOf('=');if(at<1)throw new Error('每行应为 KEY=value：'+line);result[line.slice(0,at).trim()]=line.slice(at+1)}return result}
async function refresh(){if(loading.value)return;loading.value=true;try{const result=await get('/docker/containers');containers.value=result.items||[];if(!result.available)throw new Error(result.error||'Docker 不可用');if(!images.value.length||tab.value==='images'||createOpen.value)images.value=(await get('/docker/images')).items||[];error.value=''}catch(e){error.value=message(e)}finally{loading.value=false}}
async function changeTab(next:string){tab.value=next;await refresh()}
async function lifecycle(c:any,action:string){if(props.readOnly)return;if(action==='remove'&&!confirm(`删除已停止容器“${c.name}”？关联卷将保留。`))return;actionBusy.value=true;try{await post(`/docker/containers/${encodeURIComponent(c.id)}/${action}`);notify('容器操作已完成');await refresh()}catch(e){notify(message(e),true)}finally{actionBusy.value=false}}
async function showLogs(c:any){logsName.value=c.name;containerLogs.value='正在读取最近 200 行…';try{containerLogs.value=(await get(`/docker/containers/${encodeURIComponent(c.id)}/logs?tail=200`)).logs||'暂无日志'}catch(e){containerLogs.value=message(e)}}
async function inspect(c:any){try{inspectData.value=await get(`/docker/containers/${encodeURIComponent(c.id)}/inspect`)}catch(e){notify(message(e),true)}}
async function pull(){if(props.readOnly)return;const name=imageInput.value.trim();if(!name)return;actionBusy.value=true;try{await post('/docker/images/pull',{image:name});notify('镜像已拉取');imageInput.value='';await changeTab('images')}catch(e){notify(message(e),true)}finally{actionBusy.value=false}}
async function removeImage(image:any){if(props.readOnly)return;if(!confirm('删除未使用镜像 '+(image.tags?.join(', ')||image.id)+'？'))return;actionBusy.value=true;try{await del('/docker/images/'+encodeURIComponent(image.id));await changeTab('images')}catch(e){notify(message(e),true)}finally{actionBusy.value=false}}
function selected(event:Event,kind:string){const input=event.target as HTMLInputElement;const files=Array.from(input.files||[]);input.value='';if(kind==='load')selectedImport.value=files[0]||null;else if(kind==='archive')contextFile.value=files[0]||null;else if(kind==='folder')contextFiles.value=files;else{if(files[0]?.size>1024*1024){notify('单个 Dockerfile 不能超过 1 MiB',true);return}dockerfile.value=files[0]||null}}
function appendLog(line:string){if(!line)return;const list=line.replace(/\r/g,'').split('\n').filter(Boolean).map(x=>x.length>16384?x.slice(0,16384)+'…':x);streamLogs.value.push(...list);while(streamLogs.value.length>800||streamLogs.value.join('\n').length>256*1024)streamLogs.value.shift()}
function progress(frame:DockerEvent){if(frame.type==='complete'&&frame.ok===true){streamMessage.value='Docker 已确认完成';streamProgress.value=100;return}const event=(frame.event&&typeof frame.event==='object'?frame.event:frame) as DockerEvent;if(event.stream)appendLog(event.stream);if(event.status){streamMessage.value=[event.id,event.status,event.progress].filter(Boolean).join(' · ');appendLog(streamMessage.value)}if(event.aux?.ID)appendLog('镜像 ID：'+event.aux.ID);if(event.error)appendLog('错误：'+event.error);const detail=event.progressDetail as {current?:number,total?:number}|undefined;if(detail?.total&&typeof detail.current==='number')streamProgress.value=Math.max(0,Math.min(100,detail.current/detail.total*100))}
async function runStream(kind:string,path:string,body:Blob){if(busy.value)return;streamBusy.value=true;streamKind.value=kind;streamStatus.value='running';streamLogs.value=[];streamProgress.value=null;streamMessage.value='正在传输 '+bytes(body.size)+'，等待 Docker 输出…';error.value='';controller=new AbortController();let completed=false;try{await dockerStream(path,body,controller.signal,progress);completed=true;streamStatus.value='completed';notify(kind+'完成')}catch(e:any){streamStatus.value=e.name==='AbortError'?'canceled':'failed';streamMessage.value=e.name==='AbortError'?'进度连接已中断，Docker 端结果需刷新确认':message(e);appendLog(streamMessage.value);notify(streamMessage.value,true)}finally{streamBusy.value=false;controller=null}if(completed){await refresh();try{images.value=(await get('/docker/images')).items||[]}catch(e){notify(kind+'已完成，但镜像列表刷新失败：'+message(e),true)}}}
async function loadOffline(){if(props.readOnly)return;if(!selectedImport.value)return;await runStream('离线镜像导入','/docker/images/load',selectedImport.value)}
async function buildImage(){if(props.readOnly)return;try{if(!build.tag.trim())throw new Error('请输入构建后的镜像标签');let body:Blob;if(buildSource.value==='archive'){if(!contextFile.value)throw new Error('请选择 TAR 构建上下文');body=contextFile.value}else if(buildSource.value==='dockerfile'){if(!dockerfile.value)throw new Error('请选择 Dockerfile');body=contextTar([{file:dockerfile.value,path:build.dockerfile||'Dockerfile'}])}else{if(!contextFiles.value.length)throw new Error('请选择构建文件夹');const root=contextFiles.value[0].webkitRelativePath.split('/')[0];body=contextTar(contextFiles.value.map(file=>({file,path:file.webkitRelativePath.startsWith(root+'/')?file.webkitRelativePath.slice(root.length+1):file.name})))}await runStream('镜像构建','/docker/build?'+query({tag:build.tag.trim(),dockerfile:build.dockerfile||'Dockerfile',target:build.target||undefined,pull:build.pull,nocache:build.nocache,buildargs:JSON.stringify(pairs(build.args))}),body)}catch(e){notify(message(e),true)}}
function cancelStream(){if(props.readOnly)return;if(confirm('中断进度连接和当前上传？Docker 端可能已开始处理，随后请刷新核对结果。'))controller?.abort()}

const createOpen=ref(false),formTab=ref('basic'),formError=ref('')
const formTabs=[['basic','基本'],['env','环境'],['network','网络'],['storage','存储'],['resources','资源'],['health','健康检查'],['security','权限'],['advanced','高级 JSON']]
function defaults(){return {name:'',image:'',start:true,command:'',entrypoint:'',user:'',workdir:'',hostname:'',env:'',labels:'',network:'bridge',restart:'no',retry:3,dns:'',extraHosts:'',memory:0,memorySwap:0,cpus:0,cpuShares:0,cpuset:'',pids:256,privileged:false,readOnly:false,init:true,noNewPrivileges:true,capAdd:'',capDrop:'',healthMode:'inherit',healthCommand:'',healthInterval:30,healthTimeout:5,healthRetries:3,healthStart:0,logDriver:'local',logOptions:'max-size=10m\nmax-file=2',advanced:'{}'}}
const form=reactive(defaults()),ports=ref<any[]>([]),mounts=ref<any[]>([]),devices=ref<any[]>([])
const tags=computed(()=>images.value.flatMap(i=>i.tags||[]).filter((s:string)=>s&&s!=='<none>:<none>'))
function merge(base:any,extra:any):any{for(const [key,value]of Object.entries(extra)){if(value&&typeof value==='object'&&!Array.isArray(value)&&base[key]&&typeof base[key]==='object'&&!Array.isArray(base[key]))base[key]=merge(base[key],value);else base[key]=value}return base}
function engineConfig(){
 if(!form.image.trim())throw new Error('镜像不能为空')
 const host:any={NetworkMode:form.network||'bridge',RestartPolicy:{Name:form.restart,MaximumRetryCount:form.restart==='on-failure'?Number(form.retry)||0:0},ReadonlyRootfs:form.readOnly,Privileged:form.privileged,Init:form.init}
 const config:any={Image:form.image.trim(),HostConfig:host}
 if(form.command.trim())config.Cmd=lines(form.command);if(form.entrypoint.trim())config.Entrypoint=lines(form.entrypoint);if(form.user)config.User=form.user;if(form.workdir)config.WorkingDir=form.workdir;if(form.hostname)config.Hostname=form.hostname
 if(form.env.trim())config.Env=lines(form.env);if(form.labels.trim())config.Labels=pairs(form.labels)
 if(form.dns.trim())host.Dns=lines(form.dns);if(form.extraHosts.trim())host.ExtraHosts=lines(form.extraHosts).map(line=>line.includes('=')?line.replace('=',':'):line)
 for(const port of ports.value){const n=Number(port.container);if(!Number.isInteger(n)||n<1||n>65535)throw new Error('容器端口必须为 1–65535');const key=n+'/'+port.protocol;(config.ExposedPorts??={})[key]={};(host.PortBindings??={})[key]=[{HostIp:port.ip,HostPort:port.host}]}
 for(const mount of mounts.value){if(!mount.target.startsWith('/'))throw new Error('挂载目标必须是绝对路径');if(mount.type==='tmpfs'){(host.Tmpfs??={})[mount.target]=mount.source||'size=64m'}else{if(!mount.source)throw new Error('挂载源不能为空');(host.Mounts??=[]).push({Type:mount.type,Source:mount.source,Target:mount.target,ReadOnly:mount.readOnly})}}
 if(form.memory>0)host.Memory=Math.round(form.memory*1024*1024);if(form.memorySwap!==0)host.MemorySwap=form.memorySwap<0?-1:Math.round(form.memorySwap*1024*1024);if(form.cpus>0)host.NanoCpus=Math.round(form.cpus*1e9);if(form.cpuShares>0)host.CpuShares=form.cpuShares;if(form.cpuset)host.CpusetCpus=form.cpuset;if(form.pids>0)host.PidsLimit=form.pids
 if(form.capAdd.trim())host.CapAdd=lines(form.capAdd).map(s=>s.toUpperCase());if(form.capDrop.trim())host.CapDrop=lines(form.capDrop).map(s=>s.toUpperCase());if(form.noNewPrivileges)host.SecurityOpt=['no-new-privileges']
 if(devices.value.length)host.Devices=devices.value.map(d=>({PathOnHost:d.host,PathInContainer:d.container,CgroupPermissions:d.permissions||'rwm'}))
 if(form.logDriver)host.LogConfig={Type:form.logDriver,Config:pairs(form.logOptions)}
 if(form.healthMode==='none')config.Healthcheck={Test:['NONE']};else if(form.healthMode==='shell'){if(!form.healthCommand.trim())throw new Error('健康检查命令不能为空');config.Healthcheck={Test:['CMD-SHELL',form.healthCommand],Interval:Math.round(form.healthInterval*1e9),Timeout:Math.round(form.healthTimeout*1e9),Retries:form.healthRetries,StartPeriod:Math.round(form.healthStart*1e9)}}
 let advanced:any;try{advanced=JSON.parse(form.advanced||'{}')}catch{throw new Error('高级 Engine JSON 格式无效')};if(!advanced||typeof advanced!=='object'||Array.isArray(advanced))throw new Error('高级 JSON 必须是对象')
 return merge(config,advanced)
}
const configPreview=computed(()=>{try{return JSON.stringify(engineConfig(),null,2)}catch(e){return message(e)}})
async function openCreate(source?:any){if(props.readOnly)return;Object.assign(form,defaults());ports.value=[];mounts.value=[];devices.value=[];formTab.value='basic';formError.value='';if(source){form.image=source.image||source.config?.Image||'';const config={...source.config};delete config.Env;delete config.Hostname;form.advanced=JSON.stringify(config,null,2)}createOpen.value=true;try{const [im,net,vol]=await Promise.all([get('/docker/images'),get('/docker/networks'),get('/docker/volumes')]);images.value=im.items||[];networks.value=net.items||[];volumes.value=vol.items||[]}catch(e){formError.value=message(e)}}
async function create(){if(props.readOnly)return;formError.value='';try{const config=engineConfig();actionBusy.value=true;const result=await post('/docker/containers/create',{name:form.name.trim(),start:form.start,config});createOpen.value=false;notify(result.started?'容器已创建并启动':'容器已创建');await refresh()}catch(e:any){const details=e.details||{};formError.value=details.created?'容器已创建，但启动失败：'+(details.startError||message(e))+'。容器已保留，可在列表检查。':message(e);if(details.created)await refresh()}finally{actionBusy.value=false}}
function beforeLeave(){return !streamBusy.value||confirm('镜像操作仍在进行。继续切换页面会保留后台连接；请勿关闭整个页面。')}
function beforeUnload(event:BeforeUnloadEvent){if(streamBusy.value){event.preventDefault();event.returnValue=''}}
function resume(){active=true;if(!timer)timer=setInterval(()=>{if(active&&!document.hidden&&!busy.value&&!createOpen.value)void refresh()},5000)}
function suspend(){active=false}
onMounted(()=>{void refresh();resume();window.addEventListener('beforeunload',beforeUnload)})
onActivated(resume);onDeactivated(suspend)
onBeforeUnmount(()=>{if(timer)clearInterval(timer);controller?.abort();if(streamBusy.value)notify('镜像进度连接已关闭；请刷新 Docker 状态确认最终结果',true);window.removeEventListener('beforeunload',beforeUnload)})
defineExpose({refresh,beforeLeave,isBusy:busy})
</script>

<template>
 <section class="docker-panel" :class="{'read-only':readOnly}">
  <div v-if="error" class="notice danger">
   <span>{{error}}</span>
   <button type="button" class="btn sm" @click="error=''">关闭</button>
  </div>

  <div class="stat-strip">
   <div class="stat-cell"><span class="stat-label"><Icon name="container" :size="13"/>运行中</span><b class="stat-value">{{containers.filter(c=>c.state==='running').length}}</b></div>
   <div class="stat-cell"><span class="stat-label"><Icon name="power" :size="13"/>已停止</span><b class="stat-value">{{containers.filter(c=>c.state!=='running').length}}</b></div>
   <div class="stat-cell"><span class="stat-label"><Icon name="layers" :size="13"/>镜像</span><b class="stat-value">{{images.length}}</b></div>
   <div class="stat-cell wide"><span class="stat-label"><Icon name="terminal" :size="13"/>后台任务</span><b class="stat-value text">{{streamBusy?streamKind:'无'}}</b></div>
  </div>

  <div class="toolbar">
   <div class="tabs" role="tablist" aria-label="Docker 分页">
    <button v-for="item in [['containers','容器'],['images','镜像'],['build','构建 / 离线导入']]" :key="item[0]" type="button" role="tab" :class="{active:tab===item[0]}" :aria-selected="tab===item[0]" @click="changeTab(item[0])">{{item[1]}}<span v-if="item[0]==='containers'" class="tab-count">{{containers.length}}</span><span v-else-if="item[0]==='images'" class="tab-count">{{images.length}}</span></button>
   </div>
   <div class="toolbar-tools">
    <span v-if="readOnly" class="tag warn">只读</span>
    <button type="button" class="btn" :disabled="loading" @click="refresh"><Icon name="refresh" :size="14"/>刷新</button>
    <button type="button" class="btn primary" :disabled="busy||readOnly" :title="denyTitle()" @click="openCreate()"><Icon name="plus" :size="14"/>创建容器</button>
   </div>
  </div>

  <template v-if="tab==='containers'">
   <div class="split">
    <div class="list-pane">
     <table class="ops-table">
      <thead>
       <tr><th>容器 / 镜像</th><th>状态</th><th class="num">CPU</th><th class="num">内存</th></tr>
      </thead>
      <tbody>
       <tr v-for="c in containers" :key="c.id" class="clickable" :class="{selected:current&&current.id===c.id}" @click="selectedId=c.id">
        <td><b class="cell-name">{{c.name}}</b><small class="sub">{{c.image}}</small></td>
        <td><span class="tag" :class="c.state==='running'?'ok':'muted'">{{stateLabel(c.state)}}</span><small class="sub">{{c.status}}</small></td>
        <td class="num mono">{{c.cpuAvailable===false?'采样中':Number(c.cpu||0).toFixed(1)+'%'}}</td>
        <td class="num mono">{{bytes(c.memory)}}</td>
       </tr>
       <tr v-if="!containers.length"><td colspan="4" class="table-empty">{{loading?'正在读取容器…':'暂无容器'}}</td></tr>
      </tbody>
     </table>
     <p class="page-hint">点击一行查看详情与操作；创建表单覆盖常用 Engine 配置，其他字段可通过高级 JSON 指定。</p>
    </div>
    <aside class="detail-pane">
     <template v-if="current">
      <div class="detail-head">
       <h3>{{current.name}}</h3>
       <span class="tag" :class="current.state==='running'?'ok':'muted'">{{stateLabel(current.state)}}</span>
      </div>
      <div class="kv-list">
       <div class="kv-row"><span>镜像</span><b class="mono">{{current.image}}</b></div>
       <div class="kv-row"><span>容器 ID</span><b class="mono">{{(current.id||'').slice(0,12)||'—'}}</b></div>
       <div class="kv-row"><span>状态</span><b>{{current.status||'—'}}</b></div>
       <div class="kv-row"><span>CPU</span><b class="mono">{{current.cpuAvailable===false?'采样中':Number(current.cpu||0).toFixed(1)+'%'}}</b></div>
       <div class="kv-row"><span>内存</span><b class="mono">{{bytes(current.memory)}}</b></div>
       <div class="kv-row"><span>端口</span><b class="mono"><template v-for="(p,i) in current.ports||[]" :key="i">{{p.PublicPort?p.PublicPort+' → ':''}}{{p.PrivatePort}}/{{p.Type}}<br></template><template v-if="!(current.ports||[]).length">未发布</template></b></div>
      </div>
      <div class="detail-actions">
       <button type="button" class="btn sm" @click="inspect(current)">配置</button>
       <button type="button" class="btn sm" @click="showLogs(current)">日志</button>
       <template v-if="!current.name?.includes('rock-panel')">
        <button v-if="current.state!=='running'" type="button" class="btn sm primary" :disabled="busy||readOnly" :title="denyTitle()" @click="lifecycle(current,'start')">启动</button>
        <button v-else type="button" class="btn sm" :disabled="busy||readOnly" :title="denyTitle()" @click="lifecycle(current,'stop')">停止</button>
        <button type="button" class="btn sm" :disabled="busy||readOnly" :title="denyTitle()" @click="lifecycle(current,'restart')">重启</button>
        <button v-if="current.state!=='running'" type="button" class="btn sm danger" :disabled="busy||readOnly" :title="denyTitle()" @click="lifecycle(current,'remove')">删除</button>
       </template>
       <span v-else class="tag muted">面板自身</span>
      </div>
     </template>
     <div v-else class="empty">暂无可查看的容器。</div>
    </aside>
   </div>
  </template>

  <template v-if="tab==='images'">
   <article class="card">
    <div class="card-head"><div><h2>拉取镜像</h2><p class="hint">从镜像仓库获取，或在「构建 / 离线导入」使用本机镜像包。</p></div></div>
    <form class="pull-form" @submit.prevent="pull">
     <input v-model="imageInput" class="input" placeholder="例如 nginx:stable" required aria-label="镜像名称" :disabled="busy||readOnly">
     <button class="btn primary" :disabled="busy||readOnly" :title="denyTitle()">{{actionBusy?'正在拉取…':'拉取镜像'}}</button>
    </form>
   </article>
   <div class="table-wrap">
    <table class="ops-table">
     <thead>
      <tr><th>镜像标签</th><th>ID</th><th class="num">大小</th><th>创建时间</th><th class="right">操作</th></tr>
     </thead>
     <tbody>
      <tr v-for="image in images" :key="image.id">
       <td><b class="cell-name">{{image.tags?.join(', ')||'未标记'}}</b></td>
       <td class="mono muted">{{image.id?.replace('sha256:','').slice(0,12)}}</td>
       <td class="num mono">{{bytes(image.size)}}</td>
       <td class="mono">{{time(image.created)}}</td>
       <td class="right">
        <div class="row-actions">
         <button type="button" class="btn sm" :disabled="busy||readOnly" :title="denyTitle()" @click="openCreate({image:image.tags?.[0]||image.id,config:{}})">创建容器</button>
         <button type="button" class="btn sm danger" :disabled="busy||readOnly" :title="denyTitle()" @click="removeImage(image)">删除未使用镜像</button>
        </div>
       </td>
      </tr>
      <tr v-if="!images.length"><td colspan="5" class="table-empty">暂无镜像</td></tr>
     </tbody>
    </table>
   </div>
  </template>

  <template v-if="tab==='build'">
   <div class="build-grid">
    <article class="card">
     <div class="card-head"><h2>离线镜像导入</h2><span class="tag muted">docker save</span></div>
     <div class="card-body">
      <p class="hint">选择这台电脑上的 .tar / .tar.gz 镜像包，直接传给开发板 Docker。</p>
      <input ref="importInput" type="file" accept=".tar,.tar.gz,.tgz,application/x-tar,application/gzip" class="hidden" @change="selected($event,'load')">
      <button type="button" class="file-choice" :disabled="busy||readOnly" :title="denyTitle()" @click="importInput?.click()">
       <b>{{selectedImport?.name||'选择离线镜像包'}}</b>
       <small>{{selectedImport?bytes(selectedImport.size):'TAR / TAR.GZ · 不在面板中转落盘'}}</small>
      </button>
      <button type="button" class="btn primary block" :disabled="!selectedImport||busy||readOnly" :title="denyTitle()" @click="loadOffline">{{streamBusy?'正在执行…':'导入镜像'}}</button>
     </div>
    </article>
    <article class="card">
     <div class="card-head"><h2>构建镜像</h2><span class="tag muted">Dockerfile / TAR</span></div>
     <div class="card-body">
      <div class="seg" role="group" aria-label="构建上下文类型">
       <button v-for="option in [['archive','TAR 上下文'],['dockerfile','单 Dockerfile'],['folder','本机文件夹']]" :key="option[0]" type="button" :class="{selected:buildSource===option[0]}" :disabled="busy" @click="buildSource=option[0]">{{option[1]}}</button>
      </div>
      <input ref="contextInput" type="file" accept=".tar,.tar.gz,.tgz" class="hidden" @change="selected($event,'archive')">
      <input ref="dockerfileInput" type="file" class="hidden" @change="selected($event,'dockerfile')">
      <input ref="folderInput" type="file" webkitdirectory multiple class="hidden" @change="selected($event,'folder')">
      <button type="button" class="file-choice" :disabled="busy||readOnly" :title="denyTitle()" @click="buildSource==='archive'?contextInput?.click():buildSource==='dockerfile'?dockerfileInput?.click():folderInput?.click()">{{buildSource==='archive'?(contextFile?.name||'选择 TAR / TAR.GZ 上下文'):buildSource==='dockerfile'?(dockerfile?.name||'选择 Dockerfile（≤1 MiB）'):(contextFiles.length?contextFiles.length+' 个上下文文件':'选择构建上下文文件夹')}}</button>
      <p class="hint">单 Dockerfile 适合不依赖本机 COPY 文件的构建。保留执行位、空目录或链接时请使用 TAR 上下文。</p>
      <div class="field-grid">
       <label class="field">镜像标签<input v-model="build.tag" class="input" placeholder="my-app:latest" :disabled="busy||readOnly"></label>
       <label class="field">Dockerfile 相对路径<input v-model="build.dockerfile" class="input" placeholder="Dockerfile" :disabled="busy||readOnly"></label>
       <label class="field">目标阶段（可选）<input v-model="build.target" class="input" placeholder="例如 production" :disabled="busy||readOnly"></label>
       <label class="field">Build args（每行 KEY=value）<textarea v-model="build.args" class="input" rows="2" placeholder="VERSION=1.0" :disabled="busy||readOnly"></textarea></label>
      </div>
      <div class="check-row">
       <label class="check"><input v-model="build.pull" type="checkbox" :disabled="busy||readOnly">更新基础镜像</label>
       <label class="check"><input v-model="build.nocache" type="checkbox" :disabled="busy||readOnly">不使用构建缓存</label>
      </div>
      <button type="button" class="btn primary block" :disabled="busy||!build.tag||readOnly" :title="denyTitle()" @click="buildImage">{{streamBusy?'正在执行…':'构建镜像'}}</button>
     </div>
    </article>
   </div>

   <article v-if="streamStatus!=='idle'" class="card stream-card">
    <div class="card-head">
     <div><h2>{{streamKind}}<small class="hint"> · {{statusLabel}}</small></h2></div>
     <div class="head-actions">
      <button v-if="streamBusy" type="button" class="btn sm" :disabled="readOnly" :title="denyTitle()" @click="cancelStream">中断连接</button>
      <button v-else type="button" class="btn ghost sm" @click="streamStatus='idle'">收起</button>
     </div>
    </div>
    <div class="progress-summary" :class="{failed:streamStatus==='failed'||streamStatus==='canceled'}">
     <span>{{streamMessage}}</span>
     <b v-if="streamProgress!==null" class="mono">{{streamProgress.toFixed(0)}}%</b>
    </div>
    <div v-if="streamProgress!==null" class="meter"><i :style="{width:streamProgress+'%'}"></i></div>
    <pre class="stream-log">{{streamLogs.join('\n')||'等待 Docker 返回实际进度…'}}</pre>
    <p class="page-hint">只在收到 Docker 完成确认后显示成功；切换菜单可保留进度连接，关闭网页会中断连接。</p>
   </article>
   <p class="page-hint">面板自身容器受保护。创建表单覆盖常用 Engine 配置，其他版本字段可通过高级 JSON 指定。</p>
  </template>

  <div v-if="createOpen" class="modal-backdrop" @click.self="!actionBusy&&(createOpen=false)">
   <section class="modal create-dialog">
    <div class="card-head">
     <div><h2>创建容器</h2><p class="hint">先检查配置，再创建或创建并启动。</p></div>
     <button type="button" class="icon-button" :disabled="actionBusy" aria-label="关闭" @click="createOpen=false">×</button>
    </div>
    <div class="create-tabs" role="tablist" aria-label="创建容器配置分页">
     <button v-for="item in formTabs" :key="item[0]" type="button" role="tab" :class="{active:formTab===item[0]}" :aria-selected="formTab===item[0]" @click="formTab=item[0]">{{item[1]}}</button>
    </div>
    <form @submit.prevent="create">
    <fieldset class="create-cfg" :disabled="readOnly">
     <div class="create-content">
      <div v-if="formError" class="notice danger"><span>{{formError}}</span></div>

      <div v-if="formTab==='basic'" class="field-grid">
       <label class="field">名称<input v-model="form.name" class="input" placeholder="留空由 Docker 自动生成"></label>
       <label class="field">镜像
        <input v-model="form.image" class="input" list="docker-image-tags" placeholder="nginx:stable" required>
        <datalist id="docker-image-tags"><option v-for="tag in tags" :key="tag" :value="tag"></option></datalist>
       </label>
       <label class="field span2">命令 Cmd<small>每行一个参数，不自动运行 shell</small><textarea v-model="form.command" class="input" rows="4" placeholder="nginx&#10;-g&#10;daemon off;"></textarea></label>
       <label class="field span2">Entrypoint<small>每行一个参数；留空继承镜像</small><textarea v-model="form.entrypoint" class="input" rows="4"></textarea></label>
       <label class="field">运行用户<input v-model="form.user" class="input" placeholder="例如 1000:1000"></label>
       <label class="field">工作目录<input v-model="form.workdir" class="input" placeholder="/app"></label>
       <label class="field">主机名<input v-model="form.hostname" class="input" placeholder="默认由 Docker 设置"></label>
       <label class="check span2"><input v-model="form.start" type="checkbox">创建后立即启动</label>
      </div>

      <div v-if="formTab==='env'" class="field-grid">
       <label class="field">环境变量<small>每行 KEY=value</small><textarea v-model="form.env" class="input" rows="12" placeholder="TZ=Asia/Shanghai"></textarea></label>
       <label class="field">Labels<small>每行 KEY=value</small><textarea v-model="form.labels" class="input" rows="12" placeholder="app=my-service"></textarea></label>
      </div>

      <div v-if="formTab==='network'">
       <div class="field-grid">
        <label class="field">网络模式 / 网络名称
         <input v-model="form.network" class="input" list="docker-network-names">
         <datalist id="docker-network-names"><option value="bridge"></option><option value="host"></option><option value="none"></option><option v-for="n in networks" :key="n.id||n.Id" :value="n.name||n.Name"></option></datalist>
        </label>
        <label class="field">重启策略
         <select v-model="form.restart" class="input"><option value="no">不自动重启</option><option value="unless-stopped">unless-stopped</option><option value="always">always</option><option value="on-failure">on-failure</option></select>
        </label>
        <label v-if="form.restart==='on-failure'" class="field">最大重试次数<input v-model.number="form.retry" class="input" type="number" min="0"></label>
        <label class="field">DNS（每行一个）<textarea v-model="form.dns" class="input" rows="3" placeholder="192.168.50.1"></textarea></label>
        <label class="field">Extra hosts（每行主机名=IP）<textarea v-model="form.extraHosts" class="input" rows="3" placeholder="service.local=192.168.50.10"></textarea></label>
       </div>
       <div class="subheading"><h3>发布端口</h3><button type="button" class="btn ghost sm" :disabled="readOnly" :title="denyTitle()" @click="ports.push({ip:'',host:'',container:'',protocol:'tcp'})">＋ 添加端口</button></div>
       <div v-for="(port,i) in ports" :key="i" class="repeat-row port-row">
        <input v-model="port.ip" class="input" placeholder="宿主 IP（空=所有）" aria-label="宿主 IP" :disabled="readOnly">
        <input v-model="port.host" class="input" placeholder="宿主端口（空=随机）" aria-label="宿主端口" :disabled="readOnly">
        <span class="arrow">→</span>
        <input v-model="port.container" class="input" placeholder="容器端口" aria-label="容器端口" :disabled="readOnly">
        <select v-model="port.protocol" class="input" aria-label="协议" :disabled="readOnly"><option>tcp</option><option>udp</option><option>sctp</option></select>
        <button type="button" class="btn sm danger" :disabled="readOnly" :title="denyTitle()" @click="ports.splice(i,1)">×</button>
       </div>
       <p class="hint">host 网络使用宿主网络栈，端口发布配置由 Docker 按实际模式处理。</p>
      </div>

      <div v-if="formTab==='storage'">
       <div class="subheading"><h3>挂载</h3><button type="button" class="btn ghost sm" :disabled="readOnly" :title="denyTitle()" @click="mounts.push({type:'bind',source:'',target:'',readOnly:false})">＋ 添加挂载</button></div>
       <datalist id="docker-volume-names"><option v-for="v in volumes" :key="v.name||v.Name" :value="v.name||v.Name"></option></datalist>
       <div v-for="(mount,i) in mounts" :key="i" class="mount-row">
        <div class="repeat-row">
         <select v-model="mount.type" class="input" aria-label="挂载类型" :disabled="readOnly"><option value="bind">宿主 bind</option><option value="volume">命名卷</option><option value="tmpfs">tmpfs</option></select>
         <input v-model="mount.source" class="input" :list="mount.type==='volume'?'docker-volume-names':undefined" :placeholder="mount.type==='tmpfs'?'选项，例如 size=64m':'宿主绝对路径 / 卷名称'" aria-label="来源" :disabled="readOnly">
         <span class="arrow">→</span>
         <input v-model="mount.target" class="input" placeholder="容器内绝对路径" aria-label="挂载目标" :disabled="readOnly">
         <button type="button" class="btn sm danger" :disabled="readOnly" :title="denyTitle()" @click="mounts.splice(i,1)">×</button>
        </div>
        <label class="check"><input v-model="mount.readOnly" type="checkbox" :disabled="readOnly">只读挂载</label>
       </div>
       <div v-if="!mounts.length" class="empty">未添加挂载，使用镜像和 Docker 的默认卷配置。</div>
      </div>

      <div v-if="formTab==='resources'" class="field-grid">
       <label class="field">CPU 核数配额（0=不限制）<input v-model.number="form.cpus" class="input" type="number" min="0" step="0.1"></label>
       <label class="field">内存 MiB（0=不限制）<input v-model.number="form.memory" class="input" type="number" min="0"></label>
       <label class="field">内存 + Swap MiB（0=默认，-1=不限）<input v-model.number="form.memorySwap" class="input" type="number" min="-1"></label>
       <label class="field">CPU shares（0=默认）<input v-model.number="form.cpuShares" class="input" type="number" min="0"></label>
       <label class="field">CPU 亲和性<input v-model="form.cpuset" class="input" placeholder="例如 0-3 或 4,5"></label>
       <label class="field">进程 / 线程数上限（0=不限制）<input v-model.number="form.pids" class="input" type="number" min="0"></label>
       <p class="hint span2">资源配额作用于新建容器；其他控制器选项可在高级 JSON 中设置。</p>
      </div>

      <div v-if="formTab==='health'" class="field-grid">
       <label class="field">健康检查模式
        <select v-model="form.healthMode" class="input"><option value="inherit">继承镜像</option><option value="none">禁用</option><option value="shell">CMD-SHELL</option></select>
       </label>
       <label v-if="form.healthMode==='shell'" class="field span2">检查命令<input v-model="form.healthCommand" class="input" placeholder="例如 curl -f http://127.0.0.1/ || exit 1"></label>
       <template v-if="form.healthMode==='shell'">
        <label class="field">间隔（秒）<input v-model.number="form.healthInterval" class="input" type="number" min="1"></label>
        <label class="field">超时（秒）<input v-model.number="form.healthTimeout" class="input" type="number" min="1"></label>
        <label class="field">失败重试次数<input v-model.number="form.healthRetries" class="input" type="number" min="1"></label>
        <label class="field">启动宽限（秒）<input v-model.number="form.healthStart" class="input" type="number" min="0"></label>
       </template>
      </div>

      <div v-if="formTab==='security'">
       <div class="check-row security-checks">
        <label class="check"><input v-model="form.privileged" type="checkbox">Privileged</label>
        <label class="check"><input v-model="form.readOnly" type="checkbox">只读根文件系统</label>
        <label class="check"><input v-model="form.init" type="checkbox">Init 进程</label>
        <label class="check"><input v-model="form.noNewPrivileges" type="checkbox">no-new-privileges</label>
       </div>
       <div class="field-grid">
        <label class="field">增加 capabilities（每行一个）<textarea v-model="form.capAdd" class="input" rows="4" placeholder="NET_ADMIN"></textarea></label>
        <label class="field">移除 capabilities（每行一个）<textarea v-model="form.capDrop" class="input" rows="4" placeholder="ALL"></textarea></label>
       </div>
       <div class="subheading"><h3>设备映射</h3><button type="button" class="btn ghost sm" :disabled="readOnly" :title="denyTitle()" @click="devices.push({host:'',container:'',permissions:'rwm'})">＋ 添加设备</button></div>
       <div v-for="(device,i) in devices" :key="i" class="repeat-row device-row">
        <input v-model="device.host" class="input" placeholder="宿主设备路径" aria-label="宿主设备路径" :disabled="readOnly">
        <span class="arrow">→</span>
        <input v-model="device.container" class="input" placeholder="容器设备路径" aria-label="容器设备路径" :disabled="readOnly">
        <input v-model="device.permissions" class="input" placeholder="rwm" aria-label="权限" :disabled="readOnly">
        <button type="button" class="btn sm danger" :disabled="readOnly" :title="denyTitle()" @click="devices.splice(i,1)">×</button>
       </div>
       <div class="field-grid logging-fields">
        <label class="field">日志驱动<input v-model="form.logDriver" class="input" placeholder="local / json-file / none"></label>
        <label class="field">日志选项（KEY=value）<textarea v-model="form.logOptions" class="input" rows="3"></textarea></label>
       </div>
      </div>

      <div v-if="formTab==='advanced'">
       <p class="hint">填写 Docker Engine create JSON 对象，与表单合并；同名字段以此处为准。不同 Engine 版本支持的字段由服务端校验。</p>
       <textarea v-model="form.advanced" class="input json-editor" rows="15" spellcheck="false"></textarea>
       <details>
        <summary>查看最终 Engine 配置</summary>
        <pre class="config-preview">{{configPreview}}</pre>
       </details>
      </div>
     </div>
     <div class="create-footer">
      <label class="check"><input v-model="form.start" type="checkbox">创建后启动</label>
      <button type="button" class="btn" :disabled="actionBusy" @click="createOpen=false">取消</button>
      <button class="btn primary" :disabled="actionBusy||!form.image.trim()||readOnly" :title="denyTitle()">{{actionBusy?'正在创建…':form.start?'创建并启动':'创建容器'}}</button>
     </div>
        </fieldset>
    </form>
   </section>
  </div>

  <div v-if="logsName" class="modal-backdrop" @click.self="logsName=''">
   <section class="modal log-modal">
    <div class="card-head">
     <h2>{{logsName}} · 最近日志</h2>
     <button type="button" class="icon-button" aria-label="关闭" @click="logsName=''">×</button>
    </div>
    <pre class="log-body">{{containerLogs}}</pre>
   </section>
  </div>

  <div v-if="inspectData" class="modal-backdrop" @click.self="inspectData=null">
   <section class="modal inspect-dialog">
    <div class="card-head">
     <h2>{{inspectData.name}} · 容器配置</h2>
     <button type="button" class="icon-button" aria-label="关闭" @click="inspectData=null">×</button>
    </div>
    <p class="hint">环境变量值不会回传。基于此创建时，请重新填写需要的环境变量。</p>
    <pre class="config-preview">{{JSON.stringify(inspectData.config,null,2)}}</pre>
    <div class="create-footer">
     <button type="button" class="btn" @click="inspectData=null">关闭</button>
     <button type="button" class="btn primary" :disabled="readOnly" :title="denyTitle()" @click="openCreate(inspectData);inspectData=null">基于此创建</button>
    </div>
   </section>
  </div>
 </section>
</template>

<style scoped>
/* 紧凑运维面板：细线分区、等宽数字、无渐变与重阴影。颜色/字体取 styles.css token。 */
.docker-panel{display:flex;flex-direction:column;gap:12px;min-width:0}
.hint{font-size:12px;color:var(--muted);line-height:1.5}
.mono{font-family:var(--mono);font-variant-numeric:tabular-nums}
.muted{color:var(--muted)}
.hidden{display:none}
.notice{display:flex;align-items:center;justify-content:space-between;gap:12px;border:1px solid var(--line);border-left:2px solid var(--muted);border-radius:4px;background:var(--surface);padding:9px 12px;font-size:12px;color:var(--ink-2)}
.notice.danger{border-left-color:var(--danger);color:var(--danger);background:var(--danger-soft)}
.stat-strip{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border:1px solid var(--line);border-radius:6px;background:var(--surface)}
.stat-cell{display:flex;flex-direction:column;gap:2px;padding:10px 14px;border-left:1px solid var(--line-soft);min-width:0}
.stat-cell:first-child{border-left:0}
.stat-label{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--muted)}
.stat-value{font-family:var(--mono);font-variant-numeric:tabular-nums;font-size:20px;line-height:1.2;font-weight:500;color:var(--ink)}
.stat-value.text{font-size:13px;font-family:var(--sans);font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding-top:5px}
.toolbar{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;border-bottom:1px solid var(--line)}
.toolbar-tools{display:flex;align-items:center;gap:8px;padding-bottom:8px;flex-wrap:wrap}
.tabs{display:flex;gap:2px;min-width:0;overflow:auto}
.tabs button{display:inline-flex;align-items:center;gap:6px;padding:8px 10px;font-size:13px;color:var(--muted);border-bottom:2px solid transparent;white-space:nowrap}
.tabs button:hover:not(:disabled){color:var(--ink-2)}
.tabs button.active{color:var(--ink);border-bottom-color:var(--accent);font-weight:500}
.tab-count{font-family:var(--mono);font-variant-numeric:tabular-nums;font-size:12px;color:var(--muted);background:var(--canvas);border-radius:3px;padding:0 5px;min-width:18px;text-align:center}
.tabs button.active .tab-count{background:var(--accent-soft);color:var(--accent-deep)}
.split{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:12px;align-items:start}
.list-pane{min-width:0;overflow:auto;border:1px solid var(--line);border-radius:6px;background:var(--surface)}
.ops-table{width:100%;border-collapse:collapse;font-size:13px;color:var(--ink-2)}
.ops-table th{position:sticky;top:0;z-index:1;text-align:left;font-size:12px;font-weight:500;color:var(--muted);background:var(--surface);border-bottom:1px solid var(--line);padding:7px 10px;white-space:nowrap}
.ops-table td{padding:8px 10px;border-bottom:1px solid var(--line-soft);vertical-align:top;min-width:0;overflow-wrap:anywhere}
.ops-table tbody tr:last-child td{border-bottom:0}
.ops-table tbody tr.clickable{cursor:pointer}
.ops-table tbody tr:hover{background:var(--canvas)}
.ops-table tr.selected{background:var(--accent-soft)}
.ops-table tr.selected:hover{background:var(--accent-soft)}
.ops-table .num{text-align:right;white-space:nowrap}
.ops-table .right{text-align:right}
.ops-table code{font-family:var(--mono);font-size:12px}
.cell-name{display:block;font-size:13px;font-weight:600;color:var(--ink);overflow-wrap:anywhere}
.sub{display:block;font-size:12px;color:var(--muted);margin-top:2px;overflow-wrap:anywhere}
.table-empty{text-align:center;color:var(--muted);font-size:12px;padding:22px 10px}
.table-wrap{border:1px solid var(--line);border-radius:6px;background:var(--surface);overflow:auto}
.row-actions{display:flex;gap:6px;justify-content:flex-end;flex-wrap:wrap}
.detail-pane{display:flex;flex-direction:column;gap:10px;border:1px solid var(--line);border-radius:6px;background:var(--surface);padding:12px 14px;position:sticky;top:12px;min-width:0}
.detail-head{display:flex;align-items:center;justify-content:space-between;gap:10px;border-bottom:1px solid var(--line-soft);padding-bottom:8px}
.detail-head h3{font-size:14px;font-weight:600;overflow-wrap:anywhere}
.detail-pane .hint{margin-top:-2px}
.kv-list{display:flex;flex-direction:column;gap:5px}
.kv-row{display:flex;align-items:baseline;justify-content:space-between;gap:10px;font-size:12px;color:var(--muted);min-width:0}
.kv-row>span{white-space:nowrap;flex:none}
.kv-row>b{font-weight:500;color:var(--ink-2);text-align:right;overflow-wrap:anywhere;min-width:0}
.detail-actions{display:flex;gap:6px;flex-wrap:wrap;border-top:1px solid var(--line-soft);padding-top:10px}
.card>.card-head{padding:10px 14px;border-bottom:1px solid var(--line);display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.card>.card-head h2{font-size:14px;font-weight:600}
.card>.card-head .hint{margin-top:2px}
.card>.card-body{padding:12px 14px}
.pull-form{display:flex;gap:8px;padding:12px 14px}
.pull-form .input{flex:1;min-width:0}
.build-grid{display:grid;grid-template-columns:minmax(0,.8fr) minmax(0,1.2fr);gap:12px;align-items:start}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:4px;overflow:hidden;margin-bottom:8px;max-width:100%;flex-wrap:wrap}
.seg button{padding:5px 10px;font-size:12px;color:var(--muted);background:var(--surface);border-right:1px solid var(--line)}
.seg button:last-child{border-right:0}
.seg button.selected{background:var(--accent-soft);color:var(--accent-deep);font-weight:500}
.file-choice{display:flex;flex-direction:column;align-items:flex-start;gap:2px;width:100%;border:1px dashed var(--line);border-radius:4px;background:var(--canvas);padding:14px 12px;text-align:left;margin:0 0 8px}
.file-choice:hover:not(:disabled){border-color:var(--accent)}
.file-choice b{font-size:13px;font-weight:500;color:var(--ink-2);overflow-wrap:anywhere}
.file-choice small{font-size:12px;color:var(--muted)}
.file-choice:disabled{cursor:not-allowed;opacity:.7}
.block{width:100%;justify-content:center}
.field-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 12px}
.field-grid .field{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted);min-width:0}
.field-grid .field small{font-size:12px;color:var(--faint)}
.span2{grid-column:1/-1}
.check-row{display:flex;gap:16px;flex-wrap:wrap;margin:10px 0}
.check{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--ink-2)}
.security-checks{gap:20px}
.subheading{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:12px 0 6px}
.subheading h3{font-size:12px;font-weight:600;color:var(--ink-2)}
.repeat-row{display:flex;align-items:center;gap:6px;margin-bottom:6px;min-width:0}
.repeat-row .input{min-width:0;flex:1}
.repeat-row select.input{flex:0 0 auto}
.arrow{color:var(--faint);font-size:12px;flex:none}
.mount-row{border-bottom:1px solid var(--line-soft);padding-bottom:8px;margin-bottom:8px}
.mount-row:last-child{border-bottom:0}
.empty{border:1px dashed var(--line);border-radius:4px;padding:16px 12px;text-align:center;font-size:12px;color:var(--muted);background:var(--surface)}
.page-hint{font-size:12px;color:var(--muted);line-height:1.6}
.meter{height:4px;background:var(--line-soft);border-radius:2px;overflow:hidden}
.meter>i{display:block;height:100%;background:var(--accent);transition:width .2s}
.progress-summary{display:flex;align-items:center;justify-content:space-between;gap:12px;font-size:12px;color:var(--ink-2);padding:10px 14px 8px}
.progress-summary b{font-size:13px;color:var(--accent-deep)}
.progress-summary.failed{color:var(--danger)}
.progress-summary.failed b{color:var(--danger)}
.stream-card>.meter{margin:0 14px}
.stream-log{margin:8px 14px 0;max-height:260px;overflow:auto;border:1px solid var(--line);border-radius:4px;background:var(--rail);color:var(--rail-ink);padding:10px 12px;font-family:var(--mono);font-size:12px;line-height:1.55;white-space:pre-wrap;word-break:break-all}
.stream-card>.page-hint{padding:8px 14px 12px}
.modal-backdrop{position:fixed;inset:0;z-index:70;display:flex;align-items:center;justify-content:center;padding:20px;background:color-mix(in srgb,var(--ink) 55%,transparent)}
.modal{display:flex;flex-direction:column;width:min(720px,100%);max-height:90vh;overflow:auto;background:var(--surface);border:1px solid var(--line);border-radius:6px;box-shadow:0 10px 30px rgba(19,25,28,.14)}
.create-dialog{width:min(760px,100%)}
.log-modal,.inspect-dialog{width:min(680px,100%)}
.modal>.card-head{padding:12px 16px;border-bottom:1px solid var(--line);display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex:none}
.modal>.card-head h2{font-size:14px;font-weight:600}
.create-tabs{display:flex;gap:2px;overflow:auto;border-bottom:1px solid var(--line);padding:0 10px;flex:none}
.create-tabs button{padding:8px;font-size:12px;color:var(--muted);border-bottom:2px solid transparent;white-space:nowrap}
.create-tabs button.active{color:var(--ink);border-bottom-color:var(--accent);font-weight:500}
.create-content{padding:12px 16px;overflow:auto;flex:1;min-height:0}
.create-cfg{border:0;margin:0;padding:0;min-width:0}
.create-footer{display:flex;align-items:center;justify-content:flex-end;gap:8px;border-top:1px solid var(--line);padding:10px 16px;flex:none;flex-wrap:wrap}
.create-footer .check{margin-right:auto}
.json-editor{width:100%;font-family:var(--mono);font-size:12px;line-height:1.5;margin-top:8px}
.config-preview{margin:8px 0 0;max-height:320px;overflow:auto;border:1px solid var(--line);border-radius:4px;background:var(--canvas);padding:10px 12px;font-family:var(--mono);font-size:12px;line-height:1.5;color:var(--ink-2);white-space:pre-wrap;word-break:break-all}
.inspect-dialog>.hint{padding:8px 16px 0}
.inspect-dialog>.config-preview{margin:8px 16px}
.log-body{margin:12px 16px 16px;max-height:60vh;overflow:auto;border:1px solid var(--line);border-radius:4px;background:var(--rail);color:var(--rail-ink);padding:10px 12px;font-family:var(--mono);font-size:12px;line-height:1.55;white-space:pre-wrap;word-break:break-all}
details summary{cursor:pointer;font-size:12px;color:var(--muted);margin-top:10px;padding:4px 0}
details summary:hover{color:var(--ink-2)}
.read-only .file-choice{cursor:not-allowed}
@media(max-width:1200px){.split{grid-template-columns:1fr}.detail-pane{position:static}.build-grid{grid-template-columns:1fr}}
@media(max-width:820px){.stat-strip{grid-template-columns:repeat(2,minmax(0,1fr))}.stat-cell:nth-child(1),.stat-cell:nth-child(2){border-bottom:1px solid var(--line-soft)}.stat-cell:nth-child(3){border-left:0}.field-grid{grid-template-columns:1fr}.repeat-row{flex-wrap:wrap}.repeat-row .input{flex-basis:calc(50% - 12px)}}
@media(max-width:640px){.pull-form{flex-wrap:wrap}.pull-form .input{flex-basis:100%}.toolbar-tools{width:100%}}
/* styles.css 尚未提供 .input 类时，用 token 自补同等外观。 */
.input, textarea{height:32px;padding:0 10px;background:var(--surface);border:1px solid var(--line);border-radius:4px;font-size:13px;color:var(--ink);min-width:0}
textarea, textarea.input{height:auto;padding:7px 10px;line-height:1.5;resize:vertical}
.input:hover, textarea:hover{border-color:var(--ink-2)}
.input:focus-visible, textarea:focus-visible{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
</style>
