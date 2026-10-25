package collect

import (
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
)

func parseProcessStat(text string) (procRecord, error) {
	var p procRecord
	open := strings.IndexByte(text, '(')
	close := strings.LastIndex(text, ") ")
	if open < 1 || close <= open {
		return p, fmt.Errorf("invalid stat")
	}
	var e error
	p.pid, e = strconv.Atoi(strings.TrimSpace(text[:open]))
	if e != nil {
		return p, e
	}
	p.name = text[open+1 : close]
	f := strings.Fields(text[close+2:])
	if len(f) < 22 {
		return p, fmt.Errorf("short stat")
	}
	p.state = f[0]
	p.ppid, _ = strconv.Atoi(f[1])
	p.flags, _ = strconv.ParseUint(f[6], 10, 64)
	u, e := strconv.ParseUint(f[11], 10, 64)
	if e != nil {
		return p, e
	}
	s, e := strconv.ParseUint(f[12], 10, 64)
	if e != nil {
		return p, e
	}
	p.ticks = u + s
	p.threads, _ = strconv.Atoi(f[17])
	p.start, e = strconv.ParseUint(f[19], 10, 64)
	if e != nil {
		return p, e
	}
	rss, _ := strconv.ParseInt(f[21], 10, 64)
	if rss > 0 {
		p.rss = uint64(rss) * uint64(os.Getpagesize())
	}
	return p, nil
}
func parseStatus(text string) (uid int, rss uint64) {
	uid = -1
	for _, line := range strings.Split(text, "\n") {
		f := strings.Fields(line)
		if len(f) < 2 {
			continue
		}
		switch f[0] {
		case "Uid:":
			uid, _ = strconv.Atoi(f[1])
		case "VmRSS:":
			rss, _ = strconv.ParseUint(f[1], 10, 64)
			rss *= 1024
		}
	}
	return
}
func classifyProcess(p procRecord, uid int, exe, cgroup string) (string, string) {
	if p.flags&0x00200000 != 0 {
		return "kernel", "内核线程标识"
	}
	lower := strings.ToLower(p.name)
	cg := strings.ToLower(cgroup)
	if strings.Contains(cg, "docker-") || strings.Contains(cg, "/docker/") || strings.Contains(cg, "kubepods") || strings.Contains(cg, "libpod-") {
		return "container", "容器 cgroup"
	}
	if strings.HasPrefix(exe, "/home/") || strings.HasPrefix(exe, "/data/") || strings.HasPrefix(exe, "/opt/") || strings.HasPrefix(exe, "/usr/local/") {
		return "business", "用户部署的可执行文件"
	}
	if desktopServiceUnit(cg) {
		return "system", "桌面环境或用户会话基础服务单元"
	}
	if p.name == "(sd-pam)" && strings.Contains(cg, "/init.scope") {
		return "system", "systemd 用户会话 PAM 辅助进程"
	}
	business := []string{"mihomo", "clash", "code-server", "node", "python", "ruby", "php", "nginx", "redis", "postgres", "mysql", "mariadbd", "mongod", "java", "cargo", "rustc", "gcc", "g++", "cc1", "cmake", "make", "go", "caddy", "traefik", "grafana", "prometheus", "syncthing", "qbittorrent", "aria2", "rclone", "frps", "frpc"}
	for _, name := range business {
		if lower == name || strings.HasPrefix(lower, name+"-") || strings.HasPrefix(lower, name+".") {
			return "business", "受管业务或开发工具"
		}
	}
	// Desktop background services can run under a normal user or GDM's
	// dynamically allocated UID. Their executable origin, not that UID,
	// identifies them. In particular, gjs is a general interpreter and is
	// only hidden above when its service unit identifies GNOME infrastructure.
	if desktopHelperName(lower) && systemExecutable(exe) {
		return "system", "系统桌面辅助程序"
	}
	system := []string{"systemd", "dbus", "sshd", "networkmanager", "wpa_supplicant", "bluetooth", "gdm", "polkit", "udisks", "upower", "chrony", "ntpd", "avahi", "cups", "dockerd", "containerd", "agetty", "login", "gnome", "pipewire", "wireplumber", "xorg", "xwayland", "xdg-", "rtkit", "accounts-daemon", "auditd", "rngd", "irqbalance", "boltd", "colord", "power-profiles", "modemmanager", "dnsmasq", "dhcpcd", "sddm", "thermald", "ksmtuned"}
	for _, name := range system {
		if strings.HasPrefix(lower, name) {
			return "system", "基础系统服务"
		}
	}
	if strings.Contains(cg, "user.slice") || uid >= 1000 && uid < 60000 {
		return "user", "用户会话或用户账号"
	}
	// Unknown root services remain visible: root alone never means a system process.
	return "business", "未匹配基础系统规则，可通过显示全部核查"
}

func desktopServiceUnit(cgroup string) bool {
	// systemd escapes '-' in app scopes as the literal sequence \x2d.
	cgroup = strings.ReplaceAll(strings.ToLower(cgroup), `\x2d`, "-")
	for _, marker := range []string{
		"org.gnome.settingsdaemon.", "org.gnome.shell@", "org.gnome.shell.",
		"org.gnome.screensaver", "org.gnome.sessionmanager",
		"org.freedesktop.ibus", "org.freedesktop.portal.ibus", "org.a11y.atspi.",
		"/at-spi-dbus-bus.service", "/at-spi2-registryd.service",
		"/gvfs-daemon.service", "/gvfs-udisks2-volume-monitor.service",
		"/gvfs-afc-volume-monitor.service", "/gvfs-goa-volume-monitor.service",
		"/gvfs-gphoto2-volume-monitor.service", "/gvfs-mtp-volume-monitor.service",
		"/dconf.service", "/gnome-keyring-daemon.service",
		"/gnome-session-monitor.service", "/gnome-session-manager@",
	} {
		if strings.Contains(cgroup, marker) {
			return true
		}
	}
	return false
}

func desktopHelperName(name string) bool {
	return strings.HasPrefix(name, "gsd-") || strings.HasPrefix(name, "at-spi-") ||
		strings.HasPrefix(name, "at-spi2-") || strings.HasPrefix(name, "ibus-") ||
		strings.HasPrefix(name, "gvfsd") || strings.HasPrefix(name, "gvfs-") ||
		name == "dconf-service"
}

func systemExecutable(exe string) bool {
	return strings.HasPrefix(exe, "/usr/bin/") || strings.HasPrefix(exe, "/usr/lib/") ||
		strings.HasPrefix(exe, "/usr/libexec/") || strings.HasPrefix(exe, "/bin/") ||
		strings.HasPrefix(exe, "/sbin/") || strings.HasPrefix(exe, "/usr/sbin/")
}
func processUsage(cur procRecord, old procCounter, now time.Time, hz float64) float64 {
	if cur.start != old.start || cur.ticks < old.ticks || old.at.IsZero() || now.Sub(old.at) <= 0 {
		return 0
	}
	return float64(cur.ticks-old.ticks) / hz / now.Sub(old.at).Seconds() * 100
}
func (c *Collector) ensureProcesses() []Process {
	c.procMu.Lock()
	defer c.procMu.Unlock()
	now := time.Now()
	if !c.processesAt.IsZero() && now.Sub(c.processesAt) < 2*time.Second {
		return append([]Process{}, c.processes...)
	}
	entries, e := os.ReadDir(c.cfg.ProcRoot)
	if e != nil {
		return []Process{}
	}
	items := make([]Process, 0, len(entries))
	previous := map[int]procCounter{}
	for _, entry := range entries {
		pid, e := strconv.Atoi(entry.Name())
		if e != nil || pid <= 0 {
			continue
		}
		base := filepath.Join(c.cfg.ProcRoot, entry.Name())
		p, e := parseProcessStat(readText(filepath.Join(base, "stat")))
		if e != nil {
			continue
		}
		uid, rss := parseStatus(readText(filepath.Join(base, "status")))
		if rss == 0 {
			rss = p.rss
		}
		exe, _ := os.Readlink(filepath.Join(base, "exe"))
		category, reason := classifyProcess(p, uid, exe, readText(filepath.Join(base, "cgroup")))
		user := c.users[uid]
		if user == "" {
			if uid < 0 {
				user = "未知"
			} else {
				user = strconv.Itoa(uid)
			}
		}
		cpu := processUsage(p, c.previousProcesses[pid], now, c.clockTicks)
		items = append(items, Process{PID: pid, PPID: p.ppid, Name: p.name, User: user, UID: uid, CPU: cpu, Memory: rss, Threads: p.threads, Category: category, StartTime: p.start, Reason: reason})
		previous[pid] = procCounter{p.start, p.ticks, now}
	}
	c.processes = items
	c.previousProcesses = previous
	c.processesAt = now
	for pid, cache := range c.threadCaches {
		if now.Sub(cache.at) > 30*time.Second {
			delete(c.threadCaches, pid)
			delete(c.previousThreads, pid)
		}
	}
	return append([]Process{}, items...)
}
func (c *Collector) processHandler(w http.ResponseWriter, r *http.Request) {
	items := c.ensureProcesses()
	total := len(items)
	all := r.URL.Query().Get("all") == "1"
	query := strings.ToLower(strings.TrimSpace(r.URL.Query().Get("q")))
	visible := make([]Process, 0, len(items))
	filtered := 0
	for _, p := range items {
		if !all && (p.Category == "kernel" || p.Category == "system") {
			filtered++
			continue
		}
		if query != "" && !strings.Contains(strings.ToLower(p.Name), query) && !strings.Contains(strconv.Itoa(p.PID), query) && !strings.Contains(strings.ToLower(p.User), query) {
			continue
		}
		visible = append(visible, p)
	}
	key := r.URL.Query().Get("sort")
	desc := r.URL.Query().Get("order") != "asc"
	sort.SliceStable(visible, func(i, j int) bool {
		a, b := visible[i], visible[j]
		comparison := 0
		switch key {
		case "name":
			comparison = strings.Compare(strings.ToLower(a.Name), strings.ToLower(b.Name))
		case "memory":
			if a.Memory < b.Memory {
				comparison = -1
			} else if a.Memory > b.Memory {
				comparison = 1
			}
		default:
			if a.CPU < b.CPU {
				comparison = -1
			} else if a.CPU > b.CPU {
				comparison = 1
			}
		}
		if comparison == 0 {
			return a.PID < b.PID
		}
		if desc {
			return comparison > 0
		}
		return comparison < 0
	})
	matching := len(visible)
	offset := boundedInt(r.URL.Query().Get("offset"), 0, 0, 10000000)
	limit := boundedInt(r.URL.Query().Get("limit"), 100, 1, 1000)
	if offset > matching {
		offset = matching
	}
	end := offset + limit
	if end > matching {
		end = matching
	}
	writeJSON(w, map[string]any{"items": visible[offset:end], "total": matching, "hostTotal": total, "filtered": filtered, "sampleTime": c.processSampleTime(), "cpuBasis": "single-core-100", "filterRule": "内核标识 + cgroup + 可执行路径 + 基础服务规则；root 业务保留"})
}
func (c *Collector) processSampleTime() string {
	c.procMu.Lock()
	defer c.procMu.Unlock()
	return c.processesAt.UTC().Format(time.RFC3339Nano)
}
func (c *Collector) threads(pid int) ([]Thread, int, error) {
	c.procMu.Lock()
	defer c.procMu.Unlock()
	now := time.Now()
	base := filepath.Join(c.cfg.ProcRoot, strconv.Itoa(pid))
	parentText, e := os.ReadFile(filepath.Join(base, "stat"))
	if e != nil {
		return nil, 0, e
	}
	parent, e := parseProcessStat(string(parentText))
	if e != nil {
		return nil, 0, os.ErrNotExist
	}
	if cache, ok := c.threadCaches[pid]; ok && cache.start == parent.start && now.Sub(cache.at) < 2*time.Second {
		return append([]Thread{}, cache.items...), cache.total, nil
	}
	entries, e := os.ReadDir(filepath.Join(base, "task"))
	if e != nil {
		return nil, 0, e
	}
	old := c.previousThreads[pid]
	if cache, ok := c.threadCaches[pid]; !ok || cache.start != parent.start {
		old = nil
	}
	next := map[int]procCounter{}
	items := make([]Thread, 0, len(entries))
	for _, entry := range entries {
		tid, e := strconv.Atoi(entry.Name())
		if e != nil {
			continue
		}
		p, e := parseProcessStat(readText(filepath.Join(base, "task", entry.Name(), "stat")))
		if e != nil {
			continue
		}
		items = append(items, Thread{TID: tid, Name: p.name, CPU: processUsage(p, old[tid], now, c.clockTicks), State: p.state})
		next[tid] = procCounter{p.start, p.ticks, now}
	}
	sort.Slice(items, func(i, j int) bool {
		if items[i].CPU != items[j].CPU {
			return items[i].CPU > items[j].CPU
		}
		return items[i].TID < items[j].TID
	})
	if len(c.threadCaches) >= 5 {
		for key := range c.threadCaches {
			delete(c.threadCaches, key)
			delete(c.previousThreads, key)
			break
		}
	}
	c.threadCaches[pid] = threadCache{items: items, at: now, total: len(items), start: parent.start}
	c.previousThreads[pid] = next
	return append([]Thread{}, items...), len(items), nil
}
func (c *Collector) threadHandler(w http.ResponseWriter, r *http.Request) {
	pid, e := strconv.Atoi(r.PathValue("pid"))
	if e != nil || pid <= 0 {
		writeError(w, 400, "无效进程编号")
		return
	}
	items, total, e := c.threads(pid)
	if e != nil {
		status := 500
		if os.IsNotExist(e) {
			status = 404
		}
		if os.IsPermission(e) {
			status = 403
		}
		writeError(w, status, "无法读取线程：进程已退出或无权限")
		return
	}
	offset := boundedInt(r.URL.Query().Get("offset"), 0, 0, 1000000)
	limit := boundedInt(r.URL.Query().Get("limit"), 256, 1, 1000)
	if offset > len(items) {
		offset = len(items)
	}
	end := offset + limit
	if end > len(items) {
		end = len(items)
	}
	writeJSON(w, map[string]any{"items": items[offset:end], "total": total, "sharedMemory": true, "cpuBasis": "single-core-100"})
}
