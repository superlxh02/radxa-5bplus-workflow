import { getCsrf } from './api'

export interface DockerEvent { stream?:string; status?:string; id?:string; progress?:string; error?:string; errorDetail?:{message?:string}; aux?:{ID?:string}; [key:string]:unknown }

/** Reads bounded NDJSON chunks; neither the response nor an upload is buffered whole. */
export async function dockerStream(path:string, body:BodyInit, signal:AbortSignal, onEvent:(event:DockerEvent)=>void, contentType='application/x-tar') {
 const response=await fetch('/api/v1'+path,{method:'POST',body,signal,credentials:'same-origin',headers:{'X-CSRF-Token':getCsrf(),'Content-Type':contentType}})
 if(!response.ok){const text=(await response.text()).slice(0,8192);let message=text;try{message=JSON.parse(text).error||text}catch{};throw new Error(message||`请求失败 (${response.status})`)}
 if(!response.body)throw new Error('浏览器没有提供进度流')
 const reader=response.body.getReader(),decoder=new TextDecoder();let pending='',count=0,complete=false,last:DockerEvent|null=null
 function line(value:string){if(!value.trim())return;let event:DockerEvent;try{event=JSON.parse(value)}catch{throw new Error('Docker 进度流格式无效，操作结果尚未确认')};last=event;count++;if(event.type==='complete'&&event.ok===true)complete=true;onEvent(event);if(event.error||event.errorDetail?.message)throw new Error(event.error||event.errorDetail?.message)}
 try{while(true){const {done,value}=await reader.read();if(done)break;pending+=decoder.decode(value,{stream:true});if(pending.length>1024*1024)throw new Error('Docker 单条进度消息过大');let at;while((at=pending.indexOf('\n'))>=0){line(pending.slice(0,at));pending=pending.slice(at+1)}}pending+=decoder.decode();line(pending);if(count===0||!complete)throw new Error('进度流已结束，但未收到完成确认；请刷新核对 Docker 状态');return last}
 catch(error){await reader.cancel().catch(()=>{});throw error}
 finally{reader.releaseLock()}
}

function normalized(value:string){const p=value.replaceAll('\\','/').replace(/^\.\//,'');if(!p||p.startsWith('/')||p.split('/').some(part=>part==='..'||part==='.'||part==='')||p.includes('\0'))throw new Error('构建上下文包含无效相对路径');return p}
function header(name:string,size:number,mtime:number,type='0') {
 const b=new Uint8Array(512),encoder=new TextEncoder()
 function text(offset:number,length:number,value:string){const bytes=encoder.encode(value);if(bytes.length>length)throw new Error('TAR 文件头字段过长');b.set(bytes,offset)}
 function octal(offset:number,length:number,value:number){const v=Math.max(0,Math.floor(value)).toString(8);if(v.length>=length)throw new Error('文件超过标准 TAR 大小字段，请直接上传支持大文件的 TAR 构建上下文');text(offset,length,v.padStart(length-1,'0')+'\0')}
 text(0,100,name);octal(100,8,type==='5'?0o755:0o644);octal(108,8,0);octal(116,8,0);octal(124,12,size);octal(136,12,mtime);b.fill(32,148,156);text(156,1,type);text(257,6,'ustar\0');text(263,2,'00');let checksum=0;for(const byte of b)checksum+=byte;text(148,8,checksum.toString(8).padStart(6,'0')+'\0 ');return b
}
function padding(size:number){return new Uint8Array((512-size%512)%512)}
function paxPath(name:string){const encoder=new TextEncoder();const data='path='+name+'\n';let length=encoder.encode(data).length+2;for(let i=0;i<5;i++){const actual=encoder.encode(length+' '+data).length;if(actual===length)break;length=actual}return encoder.encode(length+' '+data)}

/** Blob parts refer to existing Files; only small headers are allocated in JS. */
export function contextTar(files:{file:File;path:string}[]):Blob {
 if(!files.length)throw new Error('构建上下文为空');if(files.length>20000)throw new Error('文件夹超过 20,000 个文件，请上传预先生成的 TAR 上下文')
 const parts:BlobPart[]=[],names=new Set<string>(),dirs=new Set<string>();let sequence=0
 const safeFiles=files.map(entry=>({...entry,path:normalized(entry.path)}))
 function add(name:string,file:Blob|null,mtime:number,type='0') {const size=file?.size||0;let short=name;if(new TextEncoder().encode(name).length>100){const pax=paxPath(name);parts.push(header(`PaxHeaders/${sequence}`,pax.length,mtime,'x'),pax,padding(pax.length));short=`entry-${sequence}`};parts.push(header(short,size,mtime,type));if(file)parts.push(file,padding(size));sequence++}
 for(const entry of safeFiles){if(names.has(entry.path))throw new Error('构建上下文中有重名文件：'+entry.path);names.add(entry.path);const segments=entry.path.split('/');for(let i=1;i<segments.length;i++)dirs.add(segments.slice(0,i).join('/')+'/')}
 for(const dir of [...dirs].sort())add(dir,null,Math.floor(Date.now()/1000),'5')
 for(const entry of safeFiles)add(entry.path,entry.file,Math.floor(entry.file.lastModified/1000))
 parts.push(new Uint8Array(1024));return new Blob(parts,{type:'application/x-tar'})
}
