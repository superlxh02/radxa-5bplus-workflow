package collect

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"time"
)

type subscriber struct {
	ch   chan []byte
	view string
	pid  int
}
type threadCache struct {
	items []Thread
	at    time.Time
	total int
	start uint64
}
type Collector struct {
	cfg                        Config
	mu                         sync.RWMutex
	sampleMu                   sync.Mutex
	snapshot                   Snapshot
	frame                      []byte
	subscribers                map[uint64]subscriber
	sequence                   uint64
	history                    [300]History
	historyIndex, historyCount int
	previousCPU                map[string]cpuCounter
	previousIO                 map[string]ioCounter
	coreModels                 map[int]string
	cpuModel                   string
	storage                    []Storage
	storageAt                  time.Time
	procMu                     sync.Mutex
	processes                  []Process
	processesAt                time.Time
	previousProcesses          map[int]procCounter
	previousThreads            map[int]map[int]procCounter
	threadCaches               map[int]threadCache
	users                      map[int]string
	clockTicks                 float64
}

func New(cfg Config) *Collector {
	if cfg.ProcRoot == "" {
		cfg.ProcRoot = "/proc"
	}
	if cfg.SysRoot == "" {
		cfg.SysRoot = "/sys"
	}
	if cfg.RootMount == "" {
		cfg.RootMount = "/"
	}
	if cfg.DataMount == "" {
		cfg.DataMount = "/data"
	}
	c := &Collector{cfg: cfg, subscribers: map[uint64]subscriber{}, previousCPU: map[string]cpuCounter{}, previousIO: map[string]ioCounter{}, previousProcesses: map[int]procCounter{}, previousThreads: map[int]map[int]procCounter{}, threadCaches: map[int]threadCache{}, users: map[int]string{}, clockTicks: readClockTicks(filepath.Join(cfg.ProcRoot, "self/auxv"))}
	c.cpuModel, c.coreModels = c.cpuIdentity()
	c.readUsers()
	c.sample()
	return c
}

// Start launches the one shared sampler and returns immediately.
func (c *Collector) Start(ctx context.Context) {
	go func() {
		ticker := time.NewTicker(time.Second)
		defer ticker.Stop()
		var last time.Time
		for {
			select {
			case <-ctx.Done():
				return
			case now := <-ticker.C:
				c.mu.RLock()
				active := len(c.subscribers) > 0
				views := make([]subscriber, 0, len(c.subscribers))
				for _, s := range c.subscribers {
					views = append(views, s)
				}
				c.mu.RUnlock()
				if !active && !last.IsZero() && now.Sub(last) < 5*time.Second {
					continue
				}
				last = now
				c.sample()
				processesNeeded := false
				pids := make(map[int]bool)
				for _, s := range views {
					if s.view == "processes" {
						processesNeeded = true
						if s.pid > 0 {
							pids[s.pid] = true
						}
					}
				}
				if processesNeeded {
					c.ensureProcesses()
				}
				for pid := range pids {
					c.threads(pid)
				}
			}
		}
	}()
}

func (c *Collector) sample() {
	c.sampleMu.Lock()
	defer c.sampleMu.Unlock()
	now := time.Now()
	cpu := c.readCPU()
	mem := c.readMemory()
	disks := c.readStorage(now)
	network := c.readNetwork(now)
	thermal := c.readThermal()
	device := c.readDevice()
	uptime, _ := strconv.ParseFloat(strings.Fields(readText(filepath.Join(c.cfg.ProcRoot, "uptime")) + " 0")[0], 64)
	hostname := readText(filepath.Join(c.cfg.RootMount, "etc/hostname"))
	if hostname == "" {
		hostname = readText(filepath.Join(c.cfg.ProcRoot, "sys/kernel/hostname"))
	}
	snap := Snapshot{SampleTime: now.UTC().Format(time.RFC3339Nano), Device: device, CPU: cpu, Memory: mem, Storage: disks, Network: network, Thermal: thermal, Uptime: uptime, Hostname: hostname, Warnings: []string{}, Capabilities: map[string]bool{"cpu": len(cpu.Cores) > 0, "memory": mem.Total > 0, "storage": len(disks) > 0, "network": len(network) > 0, "thermal": len(thermal.Sensors) > 0, "fanRpm": thermal.RPM != nil, "fanPWM": thermal.PWMPercent != nil, "mmcBusSpeed": false, "processes": isDir(c.cfg.ProcRoot)}}
	if !snap.Capabilities["cpu"] {
		snap.Warnings = append(snap.Warnings, "无法读取宿主 CPU 统计")
	}
	if !snap.Capabilities["memory"] {
		snap.Warnings = append(snap.Warnings, "无法读取宿主内存")
	}
	h := History{Time: snap.SampleTime, CPU: cpu.Usage}
	for _, n := range network {
		if n.Physical && n.Up {
			h.RxBps += n.RxBps
			h.TxBps += n.TxBps
		}
	}
	if len(thermal.Sensors) > 0 {
		h.Temperature = thermal.Sensors[0].Temperature
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	c.history[c.historyIndex] = h
	c.historyIndex = (c.historyIndex + 1) % len(c.history)
	if c.historyCount < len(c.history) {
		c.historyCount++
	}
	snap.History = make([]History, 0, c.historyCount)
	first := (c.historyIndex - c.historyCount + len(c.history)) % len(c.history)
	for i := 0; i < c.historyCount; i++ {
		point := c.history[(first+i)%len(c.history)]
		// A ring bounds memory; timestamps independently bound elapsed history.
		// Without subscribers samples are five seconds apart, so 300 points
		// must not accidentally become 25 minutes of purported five-minute data.
		if at, err := time.Parse(time.RFC3339Nano, point.Time); err == nil && !at.Before(now.Add(-5*time.Minute)) {
			snap.History = append(snap.History, point)
		}
	}
	c.snapshot = snap
	c.frame, _ = json.Marshal(snap)
	for _, sub := range c.subscribers {
		select {
		case sub.ch <- c.frame:
		default:
			select {
			case <-sub.ch:
			default:
			}
			select {
			case sub.ch <- c.frame:
			default:
			}
		}
	}
}

func (c *Collector) Register(mux *http.ServeMux) {
	mux.HandleFunc("GET /api/v1/storage", func(w http.ResponseWriter, r *http.Request) {
		c.sampleMu.Lock()
		c.storageAt = time.Time{}
		disks := c.readStorage(time.Now())
		c.sampleMu.Unlock()
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		w.Header().Set("Cache-Control", "no-store")
		_ = json.NewEncoder(w).Encode(map[string]any{"items": disks})
	})
	mux.HandleFunc("GET /api/v1/snapshot", func(w http.ResponseWriter, r *http.Request) {
		c.mu.RLock()
		frame := c.frame
		c.mu.RUnlock()
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Cache-Control", "no-store")
		_, _ = w.Write(frame)
	})
	mux.HandleFunc("GET /api/v1/events", c.events)
	mux.HandleFunc("GET /api/v1/processes", c.processHandler)
	mux.HandleFunc("GET /api/v1/processes/{pid}/threads", c.threadHandler)
}
func (c *Collector) events(w http.ResponseWriter, r *http.Request) {
	if _, ok := w.(http.Flusher); !ok {
		writeError(w, 500, "不支持实时流")
		return
	}
	view := r.URL.Query().Get("view")
	pid, _ := strconv.Atoi(r.URL.Query().Get("pid"))
	if view == "" {
		view = "overview"
	}
	c.mu.Lock()
	if len(c.subscribers) >= 16 {
		c.mu.Unlock()
		writeError(w, 429, "实时连接已达上限")
		return
	}
	c.sequence++
	id := c.sequence
	sub := subscriber{ch: make(chan []byte, 1), view: view, pid: pid}
	c.subscribers[id] = sub
	initial := c.frame
	c.mu.Unlock()
	defer func() { c.mu.Lock(); delete(c.subscribers, id); c.mu.Unlock() }()
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache, no-store")
	w.Header().Set("X-Accel-Buffering", "no")
	controller := http.NewResponseController(w)
	send := func(frame []byte) bool {
		_ = controller.SetWriteDeadline(time.Now().Add(15 * time.Second))
		if _, err := fmt.Fprintf(w, "event: snapshot\ndata: %s\n\n", frame); err != nil {
			return false
		}
		return controller.Flush() == nil
	}
	if !send(initial) {
		return
	}
	heartbeat := time.NewTicker(12 * time.Second)
	defer heartbeat.Stop()
	for {
		select {
		case <-r.Context().Done():
			return
		case frame := <-sub.ch:
			if !send(frame) {
				return
			}
		case <-heartbeat.C:
			_ = controller.SetWriteDeadline(time.Now().Add(15 * time.Second))
			if _, err := fmt.Fprint(w, ": heartbeat\n\n"); err != nil {
				return
			}
			if controller.Flush() != nil {
				return
			}
		}
	}
}
func readText(path string) string {
	b, e := os.ReadFile(path)
	if e != nil {
		return ""
	}
	return strings.TrimSpace(strings.TrimRight(string(b), "\x00"))
}
func isDir(path string) bool          { s, e := os.Stat(path); return e == nil && s.IsDir() }
func number(path string) uint64       { n, _ := strconv.ParseUint(readText(path), 0, 64); return n }
func floatNumber(path string) float64 { n, _ := strconv.ParseFloat(readText(path), 64); return n }
func writeJSON(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	_ = json.NewEncoder(w).Encode(v)
}
func writeError(w http.ResponseWriter, status int, msg string) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]string{"error": msg})
}
func boundedInt(text string, def, min, max int) int {
	v, e := strconv.Atoi(text)
	if e != nil {
		return def
	}
	if v < min {
		return min
	}
	if v > max {
		return max
	}
	return v
}
func (c *Collector) baseCPU() CPU {
	return CPU{Model: c.cpuModel, Architecture: runtime.GOARCH, Cores: []Core{}}
}
