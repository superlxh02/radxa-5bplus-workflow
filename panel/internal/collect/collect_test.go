package collect

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

func fixtureFile(t *testing.T, root, path, value string) {
	t.Helper()
	p := filepath.Join(root, path)
	if err := os.MkdirAll(filepath.Dir(p), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte(value), 0644); err != nil {
		t.Fatal(err)
	}
}
func fixture(t *testing.T) *Collector {
	t.Helper()
	root := t.TempDir()
	proc := filepath.Join(root, "proc")
	sys := filepath.Join(root, "sys")
	host := filepath.Join(root, "root")
	data := filepath.Join(root, "data")
	for _, p := range []string{proc, sys, host, data} {
		if e := os.MkdirAll(p, 0755); e != nil {
			t.Fatal(e)
		}
	}
	fixtureFile(t, proc, "stat", "cpu 100 0 40 500 10 0 0 0 0 0\ncpu0 50 0 20 250 5 0 0 0\ncpu1 50 0 20 250 5 0 0 0\n")
	fixtureFile(t, proc, "meminfo", "MemTotal: 16000 kB\nMemAvailable: 10000 kB\nCached: 2000 kB\nSReclaimable: 100 kB\nShmem: 50 kB\nSwapTotal: 1000 kB\nSwapFree: 750 kB\n")
	fixtureFile(t, proc, "uptime", "1234.50 100.0")
	fixtureFile(t, proc, "loadavg", "1.42 1.16 0.98 1/10 42")
	fixtureFile(t, proc, "cpuinfo", "processor : 0\nCPU part : 0xd05\n\nprocessor : 1\nCPU part : 0xd0b\n")
	fixtureFile(t, sys, "firmware/devicetree/base/compatible", "radxa,rock-5b-plus\x00rockchip,rk3588\x00")
	fixtureFile(t, sys, "devices/system/cpu/cpufreq/policy0/related_cpus", "0")
	fixtureFile(t, sys, "devices/system/cpu/cpufreq/policy0/scaling_cur_freq", "1200000")
	fixtureFile(t, sys, "devices/system/cpu/cpufreq/policy0/cpuinfo_min_freq", "408000")
	fixtureFile(t, sys, "devices/system/cpu/cpufreq/policy0/cpuinfo_max_freq", "1800000")
	fixtureFile(t, sys, "devices/system/cpu/cpufreq/policy0/scaling_governor", "performance")
	fixtureFile(t, sys, "class/thermal/thermal_zone0/type", "soc-thermal")
	fixtureFile(t, sys, "class/thermal/thermal_zone0/temp", "52400")
	fixtureFile(t, sys, "class/thermal/thermal_zone0/policy", "step_wise")
	fixtureFile(t, sys, "class/thermal/thermal_zone0/trip_point_0_temp", "50000")
	fixtureFile(t, sys, "class/thermal/thermal_zone0/cdev0_trip_point", "0")
	fixtureFile(t, sys, "class/thermal/cooling_device0/type", "pwm-fan")
	fixtureFile(t, sys, "class/thermal/cooling_device0/cur_state", "4")
	fixtureFile(t, sys, "class/thermal/cooling_device0/max_state", "4")
	if err := os.Symlink("../cooling_device0", filepath.Join(sys, "class/thermal/thermal_zone0/cdev0")); err != nil {
		t.Fatal(err)
	}
	fixtureFile(t, proc, "1/mountinfo", "1 0 179:3 / / rw - ext4 /dev/mmcblk1p3 rw\n2 1 179:1 / /data rw - ext4 /dev/mmcblk0p1 rw\n3 1 179:1 /home /home/dev-lxh rw - ext4 /dev/mmcblk0p1 rw\n")
	fixtureFile(t, proc, "diskstats", "179 0 mmcblk0 0 0 100 0 0 0 200 0 0 0 0\n179 3 mmcblk1 0 0 50 0 0 0 100 0 0 0 0\n")
	for _, d := range []struct{ name, kind, model, size string }{{"mmcblk0", "MMC", "Y2P128", "244277248"}, {"mmcblk1", "SD", "SD32", "61071360"}} {
		fixtureFile(t, sys, "class/block/"+d.name+"/device/type", d.kind)
		fixtureFile(t, sys, "class/block/"+d.name+"/device/name", d.model)
		fixtureFile(t, sys, "class/block/"+d.name+"/size", d.size)
	}
	fixtureFile(t, host, "etc/hostname", "rock5bplus")
	fixtureFile(t, host, "etc/os-release", "NAME=\"Arch Linux\"\nPRETTY_NAME=\"Arch Linux ARM\"\nID=archarm\n")
	fixtureFile(t, proc, "sys/kernel/osrelease", "6.1.75-rockchip-g4867586ad5ce-dirty\n")
	fixtureFile(t, sys, "firmware/devicetree/base/model", "Radxa ROCK 5B Plus\x00")
	fixtureFile(t, sys, "class/devfreq/fb000000.gpu/device/of_node/compatible", "rockchip,rk3588-mali\x00arm,mali-valhall-csf\x00")
	fixtureFile(t, host, "etc/passwd", "root:x:0:0::/root:/bin/sh\ndev-lxh:x:1000:1000::/home/dev-lxh:/bin/zsh\n")
	return New(Config{ProcRoot: proc, SysRoot: sys, RootMount: host, DataMount: data})
}
func statFixture(pid int, name string, start, ticks, flags uint64) string {
	f := make([]string, 22)
	for i := range f {
		f[i] = "0"
	}
	f[0] = "R"
	f[1] = "1"
	f[6] = strconv.FormatUint(flags, 10)
	f[11] = strconv.FormatUint(ticks, 10)
	f[17] = "2"
	f[19] = strconv.FormatUint(start, 10)
	f[21] = "10"
	return fmt.Sprintf("%d (%s) %s", pid, name, strings.Join(f, " "))
}
func TestCPUPercentGuestAndReset(t *testing.T) {
	a := parseCPUStat("cpu 100 20 30 400 10 5 5 0 40 5")["cpu"]
	b := parseCPUStat("cpu 120 20 40 450 20 10 10 0 50 5")["cpu"]
	busy, user, system, wait, idle := percentages(b, a)
	if busy != 40 || user != 20 || system != 20 || wait != 10 || idle != 50 {
		t.Fatalf("bad percentages: %v %v %v %v %v", busy, user, system, wait, idle)
	}
	if busy, _, _, _, _ := percentages(a, b); busy != 0 {
		t.Fatal("reset must not produce a rate")
	}
}
func TestProcessStatNamesAndPIDReuse(t *testing.T) {
	p, e := parseProcessStat(statFixture(23, "node (worker) ) name", 100, 150, 0))
	if e != nil {
		t.Fatal(e)
	}
	if p.name != "node (worker) ) name" || p.start != 100 || p.ticks != 150 || p.rss != uint64(10*os.Getpagesize()) {
		t.Fatalf("bad parse: %+v", p)
	}
	now := time.Now()
	if v := processUsage(p, procCounter{100, 100, now.Add(-time.Second)}, now, 100); math.Abs(v-50) > .01 {
		t.Fatalf("usage %v", v)
	}
	if v := processUsage(p, procCounter{99, 100, now.Add(-time.Second)}, now, 100); v != 0 {
		t.Fatalf("reused PID inherited CPU: %v", v)
	}
}
func TestProcessClassificationKeepsBusiness(t *testing.T) {
	tests := []struct {
		name          string
		uid           int
		flags         uint64
		exe, cg, want string
	}{{"kworker/0:1", 0, 0x00200000, "", "", "kernel"}, {"nginx", 0, 0, "/usr/bin/nginx", "/system.slice/nginx.service", "business"}, {"my-root-service", 0, 0, "/usr/bin/custom", "/system.slice/custom.service", "business"}, {"worker", 0, 0, "/usr/bin/worker", "/system.slice/docker-123.scope", "container"}, {"gnome-shell", 1000, 0, "/usr/bin/gnome-shell", "/user.slice/session.scope", "system"}, {"my-app", 1000, 0, "/home/dev-lxh/app", "/user.slice/session.scope", "business"}, {"zsh", 1000, 0, "/usr/bin/zsh", "/user.slice/session.scope", "user"}, {"systemd", 0, 0, "/usr/lib/systemd/systemd", "", "system"}}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got, _ := classifyProcess(procRecord{name: tt.name, flags: tt.flags}, tt.uid, tt.exe, tt.cg)
			if got != tt.want {
				t.Fatalf("%s want %s", got, tt.want)
			}
		})
	}
}

func TestDesktopSystemServicesAndUserInterpreters(t *testing.T) {
	tests := []struct {
		name          string
		uid           int
		exe, cg, want string
	}{
		{"gsd-a11y-settin", 60578, "", "/user.slice/user-60578.slice/user@60578.service/session.slice/org.gnome.SettingsDaemon.A11ySettings.service", "system"},
		{"gjs", 60578, "", `/user.slice/user-60578.slice/user@60578.service/app.slice/app-dbus\x2d:1.2\x2dorg.gnome.Shell.Notifications.slice/dbus-:1.2-org.gnome.Shell.Notifications@0.service`, "system"},
		{"gjs", 60578, "", "/user.slice/user-60578.slice/user@60578.service/app.slice/org.gnome.ScreenSaver.service", "system"},
		{"ibus-engine-sim", 60578, "", "/user.slice/user-60578.slice/user@60578.service/session.slice/org.freedesktop.IBus.session.GNOME.service", "system"},
		{"ibus-portal", 60578, "", `/user.slice/user-60578.slice/user@60578.service/app.slice/app-dbus\x2d:1.2\x2dorg.freedesktop.portal.IBus.slice/dbus-:1.2-org.freedesktop.portal.IBus@0.service`, "system"},
		{"at-spi-bus-laun", 60578, "", "/user.slice/user-60578.slice/user@60578.service/session.slice/at-spi-dbus-bus.service", "system"},
		{"at-spi2-registr", 60578, "", `/user.slice/user-60578.slice/user@60578.service/app.slice/app-dbus\x2d:1.10\x2dorg.a11y.atspi.Registry.slice/dbus-:1.10-org.a11y.atspi.Registry@0.service`, "system"},
		{"(sd-pam)", 60578, "", "/user.slice/user-60578.slice/user@60578.service/init.scope", "system"},
		{"(sd-pam)", 1000, "", "/user.slice/user-1000.slice/user@1000.service/init.scope", "system"},
		{"gvfsd", 1000, "/usr/lib/gvfsd", "/user.slice/user-1000.slice/user@1000.service/session.slice/gvfs-daemon.service", "system"},
		{"dconf-service", 1000, "/usr/lib/dconf-service", "/user.slice/user-1000.slice/user@1000.service/app.slice/dconf.service", "system"},
		{"gsd-power", 1000, "/usr/lib/gsd-power", "/user.slice/session-2.scope", "system"},
		// The interpreter and UID alone must not hide user or business work.
		{"gjs", 1000, "/usr/bin/gjs", "/user.slice/user-1000.slice/user@1000.service/app.slice/my-script.service", "user"},
		{"gjs", 60578, "/usr/bin/gjs", "/system.slice/custom-app.service", "business"},
		{"gjs", 1000, "/home/dev-lxh/bin/gjs", "/user.slice/session-2.scope", "business"},
		{"gsd-project", 1000, "/home/dev-lxh/bin/gsd-project", "/user.slice/session-2.scope", "business"},
		{"python", 0, "/usr/bin/python", "/system.slice/custom-python.service", "business"},
		{"mihomo", 0, "/usr/local/bin/mihomo", "/system.slice/rk5b-mihomo.service", "business"},
		{"gjs", 60578, "/usr/bin/gjs", "/system.slice/docker-abc123.scope", "container"},
	}
	for _, tt := range tests {
		t.Run(tt.name+"/"+tt.want+"/"+strconv.Itoa(tt.uid), func(t *testing.T) {
			got, _ := classifyProcess(procRecord{name: tt.name}, tt.uid, tt.exe, tt.cg)
			if got != tt.want {
				t.Fatalf("classified as %s, want %s (exe=%s cgroup=%s)", got, tt.want, tt.exe, tt.cg)
			}
		})
	}
}
func TestSnapshotRealSourcesAndMissingRPM(t *testing.T) {
	c := fixture(t)
	s := c.snapshot
	if s.CPU.Model != "Rockchip RK3588" || len(s.CPU.Cores) != 2 || s.CPU.Cores[0].Model != "Cortex-A55" || s.CPU.Cores[0].FrequencyMHz != 1200 {
		t.Fatalf("bad CPU %+v", s.CPU)
	}
	if s.Memory.Used != 6000*1024 || s.Memory.Cached != 2050*1024 || s.Memory.SwapUsed != 250*1024 {
		t.Fatalf("bad memory %+v", s.Memory)
	}
	if len(s.Storage) != 2 || s.Storage[0].Kind != "microSD" || s.Storage[1].Kind != "eMMC" || s.Storage[1].Model != "Y2P128" {
		t.Fatalf("bad disks %+v", s.Storage)
	}
	if s.Thermal.RPM != nil || s.Thermal.PWMPercent != nil || s.Thermal.FanState == nil || *s.Thermal.FanState != 4 || s.Thermal.StartThreshold == nil || *s.Thermal.StartThreshold != 50 {
		t.Fatalf("thermal %+v", s.Thermal)
	}
	if s.Hostname != "rock5bplus" || s.Uptime != 1234.5 {
		t.Fatalf("bad identity %+v", s)
	}
	if s.Device.Model != "Radxa ROCK 5B+" || s.Device.GPU != "Mali-G610 MP4" || s.Device.Distro != "Arch Linux ARM" || s.Device.Kernel != "6.1.75-rockchip-g4867586ad5ce-dirty" {
		t.Fatalf("bad device %+v", s.Device)
	}
}
func TestProcessAPIHidesSystemAndPaginatesThreads(t *testing.T) {
	c := fixture(t)
	for _, p := range []struct {
		id    int
		name  string
		uid   int
		flags uint64
	}{{2, "kthreadd", 0, 0x00200000}, {10, "systemd", 0, 0}, {20, "code-server", 1000, 0}} {
		base := strconv.Itoa(p.id)
		fixtureFile(t, c.cfg.ProcRoot, base+"/stat", statFixture(p.id, p.name, 100, 100, p.flags))
		fixtureFile(t, c.cfg.ProcRoot, base+"/status", fmt.Sprintf("Uid:\t%d\t%d\t%d\t%d\nVmRSS:\t100 kB\n", p.uid, p.uid, p.uid, p.uid))
	}
	for _, tid := range []int{20, 21, 22} {
		fixtureFile(t, c.cfg.ProcRoot, fmt.Sprintf("20/task/%d/stat", tid), statFixture(tid, "worker", 100, 10, 0))
	}
	mux := http.NewServeMux()
	c.Register(mux)
	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, httptest.NewRequest("GET", "/api/v1/processes", nil))
	if rec.Code != 200 {
		t.Fatal(rec.Body.String())
	}
	var processes struct {
		Items           []Process
		Total, Filtered int
	}
	if e := json.Unmarshal(rec.Body.Bytes(), &processes); e != nil {
		t.Fatal(e)
	}
	if len(processes.Items) != 1 || processes.Items[0].PID != 20 || processes.Filtered != 2 {
		t.Fatalf("bad filter %s", rec.Body.String())
	}
	rec = httptest.NewRecorder()
	mux.ServeHTTP(rec, httptest.NewRequest("GET", "/api/v1/processes/20/threads?offset=1&limit=1", nil))
	var threads struct {
		Items        []Thread
		Total        int
		SharedMemory bool
	}
	if e := json.Unmarshal(rec.Body.Bytes(), &threads); e != nil {
		t.Fatal(e)
	}
	if len(threads.Items) != 1 || threads.Items[0].TID != 21 || threads.Total != 3 || !threads.SharedMemory {
		t.Fatalf("bad threads %s", rec.Body.String())
	}
}
func TestSSEInitialSnapshotAndCancellation(t *testing.T) {
	c := fixture(t)
	mux := http.NewServeMux()
	c.Register(mux)
	server := httptest.NewServer(mux)
	defer server.Close()
	ctx, cancel := context.WithCancel(context.Background())
	req, _ := http.NewRequestWithContext(ctx, "GET", server.URL+"/api/v1/events?view=cpu", nil)
	response, e := server.Client().Do(req)
	if e != nil {
		t.Fatal(e)
	}
	defer response.Body.Close()
	buf := make([]byte, 32)
	if _, e = io.ReadFull(response.Body, buf); e != nil {
		t.Fatal(e)
	}
	if !strings.HasPrefix(string(buf), "event: snapshot\ndata: ") {
		t.Fatalf("unexpected SSE %s", buf)
	}
	cancel()
	for deadline := time.Now().Add(time.Second); time.Now().Before(deadline); {
		c.mu.RLock()
		n := len(c.subscribers)
		c.mu.RUnlock()
		if n == 0 {
			return
		}
		time.Sleep(5 * time.Millisecond)
	}
	t.Fatal("SSE cancellation left a subscription")
}
func TestHistoryBoundAndCounterReset(t *testing.T) {
	c := fixture(t)
	for i := 0; i < 305; i++ {
		c.sample()
	}
	if len(c.snapshot.History) != 300 {
		t.Fatalf("history len %d", len(c.snapshot.History))
	}
	if got := counterRate(20, 100, time.Second); got != 0 {
		t.Fatal("reset yielded rate")
	}
	if got := counterRate(1024, 0, time.Second); got != 1024 {
		t.Fatal(got)
	}
}
func TestMountEscapesAndWholeDiskIdentity(t *testing.T) {
	entries := parseMountInfo("1 0 8:1 / /with\\040space rw - ext4 /dev/sda1 rw")
	if len(entries) != 1 || entries[0].target != "/with space" {
		t.Fatalf("%+v", entries)
	}
	for part, want := range map[string]string{"mmcblk1p3": "mmcblk1", "nvme0n1p2": "nvme0n1", "sda3": "sda", "mmcblk0": "mmcblk0"} {
		if got := parentBlock(part); got != want {
			t.Fatalf("%s => %s", part, got)
		}
	}
}

func TestHistoryElapsedWindowWithIdleSampling(t *testing.T) {
	c := fixture(t)
	old := time.Now().Add(-6 * time.Minute).UTC().Format(time.RFC3339Nano)
	recent := time.Now().Add(-time.Minute).UTC().Format(time.RFC3339Nano)
	c.history = [300]History{}
	c.history[0] = History{Time: old, CPU: 99}
	c.history[1] = History{Time: recent, CPU: 13}
	c.historyIndex, c.historyCount = 2, 2
	c.sample()
	if len(c.snapshot.History) != 2 || c.snapshot.History[0].Time != recent {
		t.Fatalf("idle sampling retained out-of-window points: %+v", c.snapshot.History)
	}
}

func TestCPUOfflineTopologyAndSharedPolicy(t *testing.T) {
	c := fixture(t)
	fixtureFile(t, c.cfg.SysRoot, "devices/system/cpu/online", "0")
	fixtureFile(t, c.cfg.SysRoot, "devices/system/cpu/present", "0-2")
	cpu := c.readCPU()
	if len(cpu.Cores) != 3 || !cpu.Cores[0].Online || cpu.Cores[1].Online || cpu.Cores[2].Online {
		t.Fatalf("bad offline topology: %+v", cpu.Cores)
	}
	if cpu.Cores[2].Usage != 0 {
		t.Fatal("omitted offline CPU got invented activity")
	}
}

func TestCounterCachesRemoveDisappearedDevices(t *testing.T) {
	c := fixture(t)
	c.previousIO["net:veth-gone"] = ioCounter{1, 2, time.Now()}
	c.previousIO["disk:sdf-gone"] = ioCounter{1, 2, time.Now()}
	c.readNetwork(time.Now())
	c.readStorage(time.Now())
	if _, ok := c.previousIO["net:veth-gone"]; ok {
		t.Fatal("deleted network device stayed in cache")
	}
	if _, ok := c.previousIO["disk:sdf-gone"]; ok {
		t.Fatal("deleted disk stayed in cache")
	}
}

func TestUnknownStatusDoesNotBecomeRoot(t *testing.T) {
	uid, rss := parseStatus("")
	if uid != -1 || rss != 0 {
		t.Fatalf("missing status treated as known account: uid=%d rss=%d", uid, rss)
	}
}

func TestProcessAPIFiltersDesktopWithoutHidingBusiness(t *testing.T) {
	c := fixture(t)
	for _, item := range []struct {
		pid  int
		name string
		uid  int
		cg   string
	}{
		{700, "gsd-keyboard", 60578, "/user.slice/user-60578.slice/user@60578.service/session.slice/org.gnome.SettingsDaemon.Keyboard.service"},
		{701, "gjs", 60578, "/user.slice/user-60578.slice/user@60578.service/app.slice/org.gnome.Shell.Notifications.service"},
		{702, "gvfsd", 1000, "/user.slice/user-1000.slice/user@1000.service/session.slice/gvfs-daemon.service"},
		{703, "gjs", 1000, "/user.slice/user-1000.slice/user@1000.service/app.slice/my-script.service"},
		{704, "mihomo", 0, "/system.slice/rk5b-mihomo.service"},
		{705, "worker", 60578, "/system.slice/docker-abc123.scope"},
	} {
		base := strconv.Itoa(item.pid)
		fixtureFile(t, c.cfg.ProcRoot, base+"/stat", statFixture(item.pid, item.name, 100, 100, 0))
		fixtureFile(t, c.cfg.ProcRoot, base+"/status", fmt.Sprintf("Uid:\t%d\t%d\t%d\t%d\n", item.uid, item.uid, item.uid, item.uid))
		fixtureFile(t, c.cfg.ProcRoot, base+"/cgroup", "0::"+item.cg)
	}
	mux := http.NewServeMux()
	c.Register(mux)
	for _, all := range []bool{false, true} {
		rec := httptest.NewRecorder()
		p := "/api/v1/processes"
		if all {
			p += "?all=1"
		}
		mux.ServeHTTP(rec, httptest.NewRequest("GET", p, nil))
		var result struct {
			Items    []Process
			Filtered int
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &result); err != nil {
			t.Fatal(err)
		}
		if all {
			if len(result.Items) != 6 || result.Filtered != 0 {
				t.Fatalf("all=1 failed to expose desktop tasks: %s", rec.Body.String())
			}
			continue
		}
		if len(result.Items) != 3 || result.Filtered != 3 {
			t.Fatalf("default desktop filter: %s", rec.Body.String())
		}
		for _, item := range result.Items {
			if item.PID < 703 {
				t.Fatalf("desktop service remained visible: %+v", item)
			}
		}
	}
}
