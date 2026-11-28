# ROCK PANEL 0.3.0

用于本机 ROCK 5B+ 的轻量管理面板，Go 1.26.10 + Vue 3 / TypeScript。新增常驻服务均运行在 Docker 中，生产镜像不含 Node、Go 编译器或数据库。

## 访问

- 地址：[http://192.168.50.100:12345](http://192.168.50.100:12345)
- 登录使用用户名 + 密码，分两种角色：`admin` 可查看并管理；只读账号的角色为 `viewer`（初始账号 `dev`），除退出登录外的一切写操作返回 403。
- 账号文件由环境变量 `PANEL_USERS_FILE` 指定，容器内默认 `/run/secrets/users`；本机初始文件 `panel/.secrets/users` 在缺失时由 deploy.py 生成，权限 0600，不提交到 Git。首次生成会为 `dev` 和 `admin` 创建随机密码，也可用 `PANEL_DEV_PASSWORD` / `PANEL_ADMIN_PASSWORD` 预置；密码只存在于该文件，服务端以 sha256 比较且不打印密码或账号内容。
- 开发板部署目录：/data/rock-panel；数据、密钥和镜像沿用 eMMC。
- 当前为局域网 HTTP。基础文件 / 文件夹上传、原生文件下载、ZIP / TAR 下载可用；直接写入访问者本机目录的增强能力需要 HTTPS、浏览器支持与显式授权。

## 已接入功能

- 设备信息：总览首屏显示板卡型号、CPU、GPU、内存、存储、发行版和内核版本，数据来自 `snapshot.device`；缺失时使用明确回退值（例如 GPU 显示“未识别”），不填入示例数据。
- 真实宿主机 CPU / 八核使用率 / 调频域 / Load Average / 内存 / 网络速率 / 温度。
- 存储管理与网络监控独立菜单；动态枚举 SD、eMMC、USB、NVMe 等介质、分区、文件系统和挂载点，双击已挂载介质进入 SFTP。硬件未暴露的数据明确显示不可用。
- 独立 CPU 页面；进程分类过滤、名称 / CPU / 内存排序，按需展开线程与分页。
- FileZilla 式对称双栏：本机授权目录与开发板均有路径栏、目录树、排序、分页、多选与双击浏览；普通账号 SFTP 从根目录浏览、文件 / 文件夹上传、当前页面内续传、流式下载、ZIP / TAR、空目录、属性和文件操作。本机写操作随 HTTPS 和浏览器目录能力启用。
- Docker：容器状态 / 资源、启停 / 重启 / 删除已停止容器、限量日志、镜像管理；支持本机离线 TAR / GZIP 镜像导入、Dockerfile / 文件夹 / TAR 上下文构建及实时日志。创建容器弹窗包含基础、环境、网络、存储、资源、健康检查、权限和高级 Engine JSON。面板自身名称与角色标签受到后端保护。
- Mihomo：平铺节点手动选择、单点 / 双并发延迟测试；多订阅 / YAML 档案、HTTP(S) 或 Clash install-config 复制链接快速导入、逐项刷新 / 激活 / 改名 / 删除、实际流量与到期信息。保留服务、自启、模式、系统代理、LAN 控制；系统代理开启后，设置页同一区块展示 `/etc/profile.d/rk5b-clash-proxy.sh` 中的终端代理变量并支持一键复制。
- 性能诊断：strace / ltrace / perf stat / perf record / tcpdump / dmesg / gdb 七个工具。页面分为「分析配置」和「分析结果」：配置区用下拉框选工具，参数由板端 schema 生成中文表单；结果区按任务所属工具切换，perf record 显示火焰图、热点函数和线程栈，strace / ltrace 显示时间线和调用表，tcpdump 显示会话，dmesg 显示内核分类，gdb 显示线程栈，perf stat 显示计数器。结果先给一句话结论、指标和带证据的中文问题项（findings），再给聚合表和 Chrome Trace 导出；原始文件只作为证据保留。tcpdump 只使用带 `cap_net_raw` 的私有副本，valgrind / ASAN / TSAN 暂不开放并说明原因。看板与 `rk5b+_perf` CLI 共用板端 runner，不新增容器或端口。
- 温控：实际传感器 / PWM，40–60°C 启动阈值、恢复 50°C、60 秒临时增强散热；始终保留内核 step_wise 与原有保护。

设备和监控数据来自真实接口，不使用设计稿示例回填。设备信息在 `device` 字段缺失时使用明确回退值，不填入示例数据；能力缺失或权限不足时显示实际状态。

## 构建与部署

本机构建依赖 Go 自动工具链下载、Node 24、npm 和 Docker。依赖由 go.sum / package-lock.json 固定。先通过当前工作区或 skill 定位器确认仓库根目录 `project_root`；本地仓库可移动、改名。

~~~sh
cd "$project_root/panel"
./build.sh
python3 deploy/deploy.py
~~~

构建脚本先生成前端与预压缩资源，再运行 Go 测试并交叉编译 Linux ARM64 二进制，最后创建 scratch 生产镜像。Go 工具链在 go.mod 锁定为 1.26.10。

部署通过已有 SSH 别名 rock5bplus：
- 创建两把专用密钥，分别限制为 loopback SFTP 与固定宿主控制入口，保留现有日常 SSH 密钥。
- 严格校验受信任的宿主 Ed25519 公钥，不接受未知指纹。
- Web 使用 UID 10001；Agent 不发布 TCP 端口，只通过共享 tmpfs Unix socket 通信。
- 发布端口仅为 192.168.50.100:12345。Web 不持有 Docker socket、宿主目录或 SSH 私钥。
- 宿主安装一次性受限 hostctl 与对应 sudo 条目；风扇服务 drop-in 读取受管阈值。既有 Mihomo 管理入口继续使用。
- 性能诊断使用第三把专用密钥，authorized_keys 强制到 `/home/dev-lxh/.local/bin/rkperf-runner rpc`；runner 为 dev-lxh 权限，不经过 sudo。deploy.py 同时把 `/usr/bin/tcpdump` 复制到 `/usr/local/libexec/rk5b-perf/tcpdump` 并只赋 `cap_net_raw+ep`，原 tcpdump 与系统包不变。

deploy.py 在需要时交互询问开发板 sudo 密码，也支持临时环境变量 ROCK_PANEL_SUDO_PASSWORD；它不会打印或保存该密码。不要把密码写入脚本或提交的环境文件。

## 运行与回退

在开发板上：

~~~sh
sudo docker compose -f /data/rock-panel/compose.yml ps
sudo docker compose -f /data/rock-panel/compose.yml logs --tail 50
sudo docker compose -f /data/rock-panel/compose.yml stop
sudo docker compose -f /data/rock-panel/compose.yml up -d --wait
~~~

更新使用同一构建 / 部署流程。脚本将旧的 current 镜像标为 previous；只有确认旧版没有安全问题时才用于回退。不要回退到已被安全更新替代的构建。

停止面板不会停止宿主 Docker、SSH、Mihomo 或内核自动散热。完整卸载需要先恢复风扇 unit 的原始入口并清理专用授权；不能先删除仍被 systemd 引用的 hostctl。用户上传文件、Docker 卷与代理配置不属于面板临时数据，不自动清理。

## 当前边界

- 队列、监控历史和登录会话只在内存中；服务重启后需要重新登录。保留下来的 .part 不会被自动删除；刷新页面后，原生文件句柄与上传运行状态会丢失；重新选择文件尚不能重新绑定旧 .part。当前 UI 续传限同一个打开页面，跨刷新 / 服务重启恢复尚未实现。
- 普通文件夹选择器可能无法提供空子目录。拖放目录可枚举空目录；HTTPS 授权目录模式按浏览器能力启用。
- 远端权限遵循 dev-lxh，受保护目录显示无权限；没有默认 root SFTP。
- 目录列表最多缓存 10,000 项并明确提示限额；更多条目可通过流式 TAR 完整导出。ZIP 有 20,000 条目 / 8 MiB 索引预算，超限建议 TAR。
- 动态 ZIP / TAR 不支持通用断点续传。单文件支持 HTTP Range，上传 API 支持当前服务内持有效上传 ID 按准确 offset 继续，UI 限当前打开页面。
- TUN 开启沿用已有 rk5b+_clash CLI 的外部新 SSH 验证和 90 秒回退；网页提供状态和关闭。
- 增强散热通过临时降低风扇启动阈值实现，60 秒由宿主 timer 恢复。它不表示独立 PWM 控制，也不承诺硬件实际转速；当前板子无 RPM 回读。
- 镜像拉取目前显示等待 / 最终结果；导入 / 构建显示真实 NDJSON 进度并以成功终帧确认。导入 / 构建共用一个重任务名额，归档上限 64 GiB，采用流式网关，不保存中转大文件。构建的镜像层与缓存由宿主 Docker 管理。
- Docker 的 pull=false 不会强制刷新基础镜像；缺失的 FROM 镜像仍可能由 Engine 下载。创建容器本身不隐式拉取镜像。RegistryAuth、BuildKit session / secret 目前未接入。创建表单覆盖常用选项，其他 Engine 字段由高级 JSON 补充并由当前 Docker 服务端校验。
- 多订阅档案源文件最多 20 份、合计 32 MiB，保存在 /data/rock-panel/profiles（目录 0700、文件 0600）。这是用户配置，不是监控数据库。已有 /data/mihomo/backups 仍按原管理器机制保留，不计入档案源文件预算。普通激活失败会恢复，未增加断电事务日志。
- 平铺节点选择作用于主要出口；规则模式仍保留订阅分流。自动 / 回退组在节点离线时可能回退，切换时核验实际出口后才报告成功。
- 当前 HTTP 下的剪贴板按钮会提示手动粘贴；支持的 HTTPS 浏览器才可直接读取剪贴板。本机文件系统写入同样需要安全上下文和目录授权，不能访问未授权的全盘。
- 性能诊断的任务目录在板端 `/home/dev-lxh/.local/state/rkperf`，默认保留 7 天 / 50 个任务 / 2 GiB；原始 pcap、perf.data 和日志只通过鉴权接口下载，viewer 只读。一次只跑一个重采集任务（dmesg 可并发），单任务最长 30 分钟；perf 火焰图需要目标程序带 `-g` 符号，缺符号时会明确提示。
- 介质整盘容量与主挂载点文件系统占用分别显示，分区详情展示其他文件系统。无挂载点时不可打开文件；未知文件系统与无法 statfs 的空间保持不可用。USB 热插拔 / NVMe 已有 fixture 回归，当前实机验证为已连接的 SD、eMMC。
- 大于 4 GiB、大目录条目压力、全浏览器兼容、HTTPS 授权本机目录写入的真实浏览器验证、双传输吞吐基线和 48 小时耐久仍需后续验收；当前冒烟测试不代表这些场景均已通过。

## 验证

~~~sh
npm --prefix web ci --no-audit --no-fund
npm --prefix web run build
go test -race ./...
python3 tests/smoke.py
python3 tests/docker_lifecycle.py
python3 tests/docker_extended_live.py
python3 tests/profiles_live.py
python3 -m unittest discover -s deploy -p 'test_*.py'
python3 -m unittest discover -s tests -p 'test_*.py'
python3 -m unittest discover -s ../operation-cli/perf -p 'test_*.py'
~~~

smoke.py 从本机通过真实 LAN API 测试，只创建并删除自己的唯一目录；docker_lifecycle.py 仅操作自己创建的无网络、无发布端口测试容器。重复运行仍会实际向开发板写入小型测试数据。

新 Docker 测试只创建自己的镜像和私有容器后清理；订阅测试仅创建 / 更新 / 删除未激活的测试档案，保留实际厂商与所选节点。测试结果按需生成至被 Git 忽略的 `reports/`，不保留历史截图和验收产物。短时性能样本不能替代长期验收。当前功能与限制见本文，接口约定见 [CONTRACTS.md](CONTRACTS.md)。
