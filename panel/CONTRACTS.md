# Implementation contracts

All endpoints use `/api/v1`. JSON errors: `{ "error": "readable message" }`. All real endpoints are authenticated by the Web gateway; Agent only listens on a private Unix socket. Modules register their own endpoints on the Agent mux.

Collector: `collect.New(Config{ProcRoot,SysRoot,RootMount,DataMount string}) *Collector`; `Start(context.Context)`; `Register(*http.ServeMux)`.
Files: `files.New(Config{Host,User,KeyFile,KnownHostsFile string}) *Service`; `Register(*http.ServeMux)`; `Close() error`. SFTP uses a dedicated key and strict known-hosts checking. Do not shell out.
Management: `manage.New(Config{DockerSocket,SSHHost,SSHUser,SSHKey,KnownHosts string}) *Service`; `Register(*http.ServeMux)`.

## Collector JSON (camelCase)
- GET `/snapshot`: `{sampleTime:string, device:{model,gpu,distro,kernel}, cpu:{model,architecture,usage:number,cores:[{id:number,model,usage:number,frequencyMHz:number,minMHz:number,maxMHz:number,policy,governor,online:boolean}],load:[number,number,number],user:number,system:number,iowait:number,idle:number},memory:{total:number,available:number,used:number,cached:number,swapTotal:number,swapUsed:number},storage:[{name,kind,model,manufacturer,mount,device,capacity:number,total:number,used:number,available:number,readBps:number,writeBps:number,busMode}],network:[{name,address,rxBps:number,txBps:number,speedMbps:number,up:boolean,physical:boolean}],thermal:{sensors:[{name,type,temperature:number}],pwmPercent:number|null,fanState:number|null,fanMax:number|null,rpm:number|null,startThreshold:number|null,policy},uptime:number,hostname,capabilities:{...},history:[{time:string,cpu:number,rxBps:number,txBps:number,temperature:number}]}`
- GET `/events?view=overview|cpu|processes|storage|thermal&pid=N`: SSE event `snapshot`, data snapshot JSON. shared bounded sampler, only expanded pid thread scanning.
- GET `/processes?sort=cpu|memory|name&order=asc|desc&q=...&all=1&offset=0&limit=100`: `{items:[{pid,ppid,name,user,uid,cpu:number,memory:number,threads:number,category,startTime}],total:number,filtered:number}`; default hides kernel/system, cpu single-core100%.
- GET `/processes/{pid}/threads`: `{items:[{tid,name,cpu:number,state}],sharedMemory:true}`.

## Management
- GET `/docker/containers`: `{items:[{id,name,image,state,status,cpu:number,memory:number,ports:[],mounts:[]}],available:boolean,error?:string}`
- POST `/docker/containers/{id}/{action}` body `{}`; actions start/stop/restart/remove. GET `/docker/containers/{id}/logs?tail=200` => `{logs:string}`.
- GET `/docker/images`: `{items:[{id,tags:[],size:number,created:number}]}`. POST `/docker/images/pull` `{image:string}`; DELETE `/docker/images/{id}`.
- GET `/proxy`: `{available,running,autostart,mode,systemProxy,lan,tun,version,groups:[{name,type,selected,nodes:[]}],error?}`. POST `/proxy/action` `{action,value?,group?,node?}`. actions start/stop/restart/autostart/mode/system-proxy/lan/tun/select/update; tun-on returns explicit external-validation requirement.
- GET `/thermal/control`: capabilities/status; POST `/thermal/control` `{action:"threshold"|"restore"|"boost",value?:number}`.

## Files (all paths POSIX absolute, ordinary dev-lxh permissions)
- GET `/files/list?path=/...&hidden=1&offset=0&limit=200&sort=name|size|modified&order=asc|desc`: `{path,parent,items:[{name,path,type:"directory"|"file"|"symlink",size:number,modified:string,mode,uid,gid,link?}],total,limited?,error?}`.
- GET `/files/stat?path=...`: entry.
- POST `/files/mkdir` `{path}`; `/files/rename` `{path,target}`; `/files/remove` `{paths:[],recursive:boolean}`; `/files/chmod` `{path,mode:string}`; `/files/copy` `{path,target,move?:boolean}`.
- POST `/files/upload/init` `{path,size:number,modified?:string,policy:"ask"|"skip"|"rename"|"overwrite"}` => `{id,offset:number,path,skipped?:boolean}`.
- PUT `/files/upload/{id}?offset=N`: octet-stream bounded chunk => `{offset:number}`; POST `/files/upload/{id}/commit`; DELETE `/files/upload/{id}?keep=1`.
- GET `/files/download?path=...`: streamed native browser download, Range where safe.
- POST `/files/archive` `{paths:[],format:"zip"|"tar"}` streamed archive; native browser download may use temporary submitted form or fetch streaming with directory writer. Also accept GET `/files/archive?paths=<JSON-array>&format=...` for native streamed download without Blob, CSRF limited to authenticated read.
- GET `/files/tasks`: `{items:[{id,name,direction,status,source,target,total,transferred,speed,error?}]}`. Queue session-memory only.

## Performance (0.3.0)

The Web gateway proxies these routes to the Agent; the Agent calls the board-side `rkperf-runner rpc` over a dedicated SSH key. A viewer may read; starting, stopping, and deleting jobs require `admin`.

- `GET /api/v1/perf/capabilities` and `GET /api/v1/perf/tools`: `{schema,host,tools:[{id,name,shortName,category,description,modes,why,fields,available,reason,version,command,modeLabels}],notSupported:[{id,name,reason,alternative}],limits:{...}}`. `tcpdump` is available only when the private capability copy exists.
- `GET /api/v1/perf/jobs?limit=30`: `{jobs:[{jobId,tool,mode,status,headline,createdAt,startedAt,finishedAt,durationMs,error,target,options}]}`. Limit is clamped to 1–100.
- `POST /api/v1/perf/jobs`: body `{tool,mode,pid?,command?,options?}`. `mode` is one of `attach`, `launch`, `capture`, or `snapshot`; `pid` and `command` are mutually exclusive. Returns HTTP 201 with the job object. Invalid input is 400, missing job 404, busy/permission 409/403, unavailable 503, timeout 504.
- `GET /api/v1/perf/jobs/{id}`: `{job,summary?}`. `summary` is the normalized `rkperf/v1` result after the job finishes.
- `GET /api/v1/perf/jobs/{id}/events?start=0`: SSE. Each event is `event: event` with one progress event; terminal state is `event: end` with `{status}`; failures may send `event: error` with `{error}`. The Agent polls the runner every 700 ms.
- `POST /api/v1/perf/jobs/{id}/stop`; `DELETE /api/v1/perf/jobs/{id}`.
- `GET /api/v1/perf/jobs/{id}/artifacts/{path...}`: streamed attachment; paths containing `..` are rejected. pcap, JSON, text, and log MIME types are set explicitly. Raw evidence is returned only to authenticated sessions.

The CLI uses the same `rkperf/v1` summary shape. `headline`, `metrics`, `findings`, `timeline`, `tables`, `artifacts`, and `nextCommands` are stable fields for dashboards and AI clients.

Web: accounts are read from `PANEL_USERS_FILE` (default `/run/secrets/users`), JSON `{"users":[{"username":"...","password":"...","role":"admin"|"viewer"}]}`. GET `/api/v1/session` => `{authenticated:true,user,role,version,csrf}` when signed in, otherwise `{authenticated:false,version}`. POST `/api/v1/login` `{username,password}` => session payload; unknown user and wrong password both 401 `{error:"用户名或密码错误"}`. POST `/api/v1/logout`. Fetch writes use `X-CSRF-Token`. A `viewer` may only issue GET/HEAD; any other method (including PUT/DELETE/PATCH) except POST `/api/v1/logout` returns 403 `{error:"只读账号仅可查看，不能执行操作"}`. CSRF is still required for admin writes. Session cookie HttpOnly/SameSite; Secure only for TLS. Initial HTTP LAN access is allowed on12345, HTTPS can be enabled later; browser directory-access enhanced API requires secure context, ordinary folder upload/ZIP works HTTP. All other endpoints are proxied to Agent. Frontend must show real errors/unavailable and never use demo fallback data.


## 0.2.0 extensions

- `GET /storage`: refresh physical-medium inventory; returns `{items}` with stable block-device `id`, physical capacity, model/vendor/serial/interface/sector/flags/cumulative IO and `partitions`. A partition has `device`, filesystem/label/UUID, byte capacity, mount list and filesystem space. `spaceAvailable=false` means statfs unavailable; zero is not an unknown sentinel. A medium's `used/total/available` describe its chosen primary mounted filesystem, not all partitions combined.
- `POST /docker/images/load`, `POST /docker/build`: raw TAR / GZIP body, max 64 GiB. The build query accepts tag/dockerfile/pull/nocache/target/buildargs. These operations share one slot. Response is NDJSON `{type:progress,operation,event:<Engine record>}` followed only on confirmed success by `{type:complete,ok:true,operation}`. Late failures use `{type:error,ok:false,error}`; HTTP 200 or EOF alone never means success. Input/output are streamed; max event 1 MiB. Disconnect cancels the Engine request, but the client must refresh actual Docker state after an interrupted operation.
- `POST /docker/containers/create`: `{name,start,config}` where config is Docker Engine's create object. All common menus compile to standard fields; advanced JSON preserves other Engine-supported fields. Server validates schema basics, duplicate casing, int64 resources and ports, and blocks reserved panel names / labels. No implicit image pull. If creation succeeds and startup fails: HTTP 409 with `id,created:true,started:false,startError`; keep the container for inspection.
- `GET /docker/containers/{id}/inspect`: selected recreate-compatible config/state/mount/network fields. Env values and sensitive configuration keys are redacted; `envKeys`, `envRedacted` and warnings identify omitted values. `GET /docker/networks`, `GET /docker/volumes` populate create options.
- `GET /proxy/profiles`: `{activeId,items,maxProfiles,maxBytes,usedBytes}`. Items contain id/name/kind/sourceHost/updatedAt/nodeCount/usage; never return full URLs, YAML or credentials.
- `POST /proxy/profiles/import`: `{name,url}` or `{name,source}`; source <=8 MiB, name 1–80 characters. HTTP(S) subscriptions and Clash install-config deep links are accepted. Import saves an inactive validated archive; explicit activate applies it. Sources <=20 archives / 32 MiB total, root-private eMMC files; no database.
- `POST /proxy/profiles/{id}/activate|update|rename` (rename body `{name}`, others `{}`); `DELETE /proxy/profiles/{id}` forbids deleting the active archive. Updating an inactive profile preserves the active vendor. Activation and active update reuse existing Mihomo validation/rollback and network flags.
- `GET /proxy/nodes`: flat sanitized nodes, selected leaf, manualAvailable and an explanatory note. `POST /proxy/nodes/select {node}` selects and verifies the actual primary exit. `POST /proxy/nodes/delay {node}` performs a bounded real delay test. Browser bulk tests use concurrency 2.

Local browser file management is limited to selected or explicitly authorized directories. HTTP folder selection supports symmetric browsing and uploads from the provided FileList. File System Access read/write operations are exposed only when supported in a secure context. Local copy/move compares actual handle identity and destination ancestor handles to prevent same-directory/case-alias deletion and recursive copy; streams file contents instead of buffering whole files.

## 0.3.0 extensions

- Accounts: Web gateway reads a users secret at startup instead of a single password. `PANEL_USERS_FILE` names the file (container default `/run/secrets/users`); a missing or invalid file aborts startup with an error instead of serving. Each entry has `username`, `password` and `role` (`admin` or `viewer`); usernames must be unique and non-empty. The gateway keeps only sha256 digests in memory and never logs passwords. `deploy.py` creates the local secret with mode 0600 and never prints its content.
- `POST /api/v1/login` `{username,password}` => `{authenticated:true,user,role,version,csrf}`. Failure => 401 `{error:"用户名或密码错误"}` without revealing which field was wrong. Per-IP 5 attempts/minute (429) and at most 5 concurrent sessions (429) are unchanged.
- `GET /api/v1/session` => `{authenticated:true,user,role,version,csrf}` or `{authenticated:false,version}`; `version` is the server version string.
- Read-only enforcement: a `viewer` session is limited to GET/HEAD; all other methods except POST `/api/v1/logout` return 403 `{error:"只读账号仅可查看，不能执行操作"}` before any Agent proxying. Logout still requires `X-CSRF-Token` and same-origin, so a read-only account can end its own session.
- `GET /api/v1/proxy/env` => `{enabled:boolean,path?:string,text?:string}`. Read via hostctl action `env`, which inspects `/etc/profile.d/rk5b-clash-proxy.sh`; a missing or empty file yields `{enabled:false}`, and a host failure yields `{enabled:false,error:string}` with HTTP 200 rather than 500. `text` is truncated to 4096 bytes. The proxy action allowlist gains `env` but the call does not take the Mihomo operation lock.
