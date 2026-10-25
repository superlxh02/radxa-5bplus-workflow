package collect

import (
	"bufio"
	"encoding/binary"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

func parseCPUStat(s string) map[string]cpuCounter {
	result := map[string]cpuCounter{}
	for _, line := range strings.Split(s, "\n") {
		f := strings.Fields(line)
		if len(f) < 5 || !strings.HasPrefix(f[0], "cpu") {
			continue
		}
		var v cpuCounter
		for i := 0; i < 8 && i+1 < len(f); i++ {
			v.values[i], _ = strconv.ParseUint(f[i+1], 10, 64)
			v.total += v.values[i]
		}
		result[f[0]] = v
	}
	return result
}
func percentages(cur, prev cpuCounter) (usage, user, system, wait, idle float64) {
	if cur.total <= prev.total {
		return
	}
	delta := float64(cur.total - prev.total)
	parts := [8]float64{}
	for i := range cur.values {
		if cur.values[i] < prev.values[i] {
			return 0, 0, 0, 0, 0
		}
		parts[i] = float64(cur.values[i]-prev.values[i]) / delta * 100
	}
	user = parts[0] + parts[1]
	system = parts[2] + parts[5] + parts[6]
	wait = parts[4]
	idle = parts[3]
	usage = 100 - idle - wait
	if usage < 0 {
		usage = 0
	}
	return
}
func (c *Collector) readCPU() CPU {
	cpu := c.baseCPU()
	onlineText := readText(filepath.Join(c.cfg.SysRoot, "devices/system/cpu/online"))
	online := parseCPUList(onlineText)
	current := parseCPUStat(readText(filepath.Join(c.cfg.ProcRoot, "stat")))
	if total, ok := current["cpu"]; ok {
		if previous, known := c.previousCPU["cpu"]; known {
			cpu.Usage, cpu.User, cpu.System, cpu.IOWait, cpu.Idle = percentages(total, previous)
		}
	}
	for name, stat := range current {
		if name == "cpu" {
			continue
		}
		id, err := strconv.Atoi(strings.TrimPrefix(name, "cpu"))
		if err != nil {
			continue
		}
		core := Core{ID: id, Model: c.coreModels[id], Online: onlineText == "" || online[id]}
		if previous, ok := c.previousCPU[name]; ok {
			core.Usage, _, _, _, _ = percentages(stat, previous)
		}
		cpu.Cores = append(cpu.Cores, core)
	}
	// Linux can omit offline CPUs from /proc/stat. Keep present hardware in
	// the topology while marking it offline, rather than inventing activity.
	present := parseCPUList(readText(filepath.Join(c.cfg.SysRoot, "devices/system/cpu/present")))
	for id := range present {
		if _, exists := current["cpu"+strconv.Itoa(id)]; !exists {
			cpu.Cores = append(cpu.Cores, Core{ID: id, Model: c.coreModels[id], Online: onlineText != "" && online[id]})
		}
	}
	sort.Slice(cpu.Cores, func(i, j int) bool { return cpu.Cores[i].ID < cpu.Cores[j].ID })
	c.previousCPU = current
	fields := strings.Fields(readText(filepath.Join(c.cfg.ProcRoot, "loadavg")))
	for i := 0; i < 3 && i < len(fields); i++ {
		cpu.Load[i], _ = strconv.ParseFloat(fields[i], 64)
	}
	policies, _ := filepath.Glob(filepath.Join(c.cfg.SysRoot, "devices/system/cpu/cpufreq/policy*"))
	for _, policy := range policies {
		related := parseCPUList(readText(filepath.Join(policy, "related_cpus")))
		if len(related) == 0 {
			related = parseCPUList(readText(filepath.Join(policy, "affected_cpus")))
		}
		freq := floatNumber(filepath.Join(policy, "scaling_cur_freq")) / 1000
		if freq == 0 {
			freq = floatNumber(filepath.Join(policy, "cpuinfo_cur_freq")) / 1000
		}
		min := floatNumber(filepath.Join(policy, "cpuinfo_min_freq")) / 1000
		max := floatNumber(filepath.Join(policy, "cpuinfo_max_freq")) / 1000
		governor := readText(filepath.Join(policy, "scaling_governor"))
		for i := range cpu.Cores {
			if related[cpu.Cores[i].ID] {
				cpu.Cores[i].FrequencyMHz = freq
				cpu.Cores[i].MinMHz = min
				cpu.Cores[i].MaxMHz = max
				cpu.Cores[i].Policy = filepath.Base(policy)
				cpu.Cores[i].Governor = governor
			}
		}
	}
	return cpu
}
func parseCPUList(text string) map[int]bool {
	out := map[int]bool{}
	for _, field := range strings.Fields(strings.ReplaceAll(text, ",", " ")) {
		pair := strings.SplitN(field, "-", 2)
		first, e := strconv.Atoi(pair[0])
		if e != nil || first < 0 || first > 4095 {
			continue
		}
		last := first
		if len(pair) == 2 {
			last, e = strconv.Atoi(pair[1])
			if e != nil || last < first || last > 4095 {
				continue
			}
		}
		for i := first; i <= last; i++ {
			out[i] = true
		}
	}
	return out
}
func (c *Collector) cpuIdentity() (string, map[int]string) {
	model := ""
	cores := map[int]string{}
	id := -1
	for _, line := range strings.Split(readText(filepath.Join(c.cfg.ProcRoot, "cpuinfo")), "\n") {
		k, v, ok := strings.Cut(line, ":")
		if !ok {
			continue
		}
		k = strings.TrimSpace(k)
		v = strings.TrimSpace(v)
		switch k {
		case "processor":
			id, _ = strconv.Atoi(v)
		case "model name", "cpu model":
			if model == "" {
				model = v
			}
			if id >= 0 {
				cores[id] = v
			}
		case "Hardware":
			if model == "" {
				model = v
			}
		case "CPU part":
			if id >= 0 {
				switch strings.ToLower(v) {
				case "0xd05":
					cores[id] = "Cortex-A55"
				case "0xd0b":
					cores[id] = "Cortex-A76"
				default:
					cores[id] = "ARM " + v
				}
			}
		}
	}
	compatible := readText(filepath.Join(c.cfg.SysRoot, "firmware/devicetree/base/compatible"))
	if strings.Contains(strings.ToLower(compatible), "rk3588") {
		model = "Rockchip RK3588"
	}
	if model == "" {
		model = readText(filepath.Join(c.cfg.SysRoot, "firmware/devicetree/base/model"))
	}
	if model == "" {
		model = "未知型号"
	}
	return model, cores
}
func (c *Collector) readMemory() Memory {
	file, err := os.Open(filepath.Join(c.cfg.ProcRoot, "meminfo"))
	if err != nil {
		return Memory{}
	}
	defer file.Close()
	values := map[string]uint64{}
	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		f := strings.Fields(scanner.Text())
		if len(f) < 2 {
			continue
		}
		v, _ := strconv.ParseUint(f[1], 10, 64)
		if len(f) > 2 && f[2] == "kB" {
			v *= 1024
		}
		values[strings.TrimSuffix(f[0], ":")] = v
	}
	available, ok := values["MemAvailable"]
	cached := values["Cached"] + values["SReclaimable"]
	if cached >= values["Shmem"] {
		cached -= values["Shmem"]
	}
	if !ok {
		available = values["MemFree"] + values["Buffers"] + cached
	}
	total := values["MemTotal"]
	if available > total {
		available = total
	}
	swap := values["SwapTotal"]
	free := values["SwapFree"]
	if free > swap {
		free = swap
	}
	return Memory{Total: total, Available: available, Used: total - available, Cached: cached, SwapTotal: swap, SwapUsed: swap - free}
}
func readClockTicks(path string) float64 {
	// AT_CLKTCK=17. Linux ARM64 and the supported build machines use 64-bit little-endian auxv.
	b, err := os.ReadFile(path)
	if err == nil {
		for i := 0; i+16 <= len(b); i += 16 {
			tag := binary.LittleEndian.Uint64(b[i : i+8])
			v := binary.LittleEndian.Uint64(b[i+8 : i+16])
			if tag == 17 && v > 0 && v <= 10000 {
				return float64(v)
			}
			if tag == 0 {
				break
			}
		}
	}
	return 100
}
