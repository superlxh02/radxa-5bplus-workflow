package collect

import (
	"path/filepath"
	"strings"
)

// readDevice reads identity details that rarely change but are useful on the
// overview: board model, GPU, distribution and kernel. Every source is
// optional so a partial host tree still produces a usable snapshot.
func (c *Collector) readDevice() Device {
	model := readText(filepath.Join(c.cfg.SysRoot, "firmware/devicetree/base/model"))
	model = strings.TrimSpace(model)
	model = strings.ReplaceAll(model, " Plus", "+")
	if model == "" {
		model = "ROCK 5B+"
	}
	distro := parseOSRelease(readText(filepath.Join(c.cfg.RootMount, "etc/os-release")))
	if distro == "" {
		distro = "Linux"
	}
	kernel := readText(filepath.Join(c.cfg.ProcRoot, "sys/kernel/osrelease"))
	if kernel == "" {
		fields := strings.Fields(readText(filepath.Join(c.cfg.ProcRoot, "version")))
		if len(fields) >= 3 {
			kernel = fields[2]
		}
	}
	return Device{Model: model, GPU: readGPU(c.cfg.SysRoot), Distro: distro, Kernel: kernel}
}

func parseOSRelease(text string) string {
	for _, line := range strings.Split(text, "\n") {
		line = strings.TrimSpace(line)
		if !strings.HasPrefix(line, "PRETTY_NAME=") {
			continue
		}
		value := strings.TrimPrefix(line, "PRETTY_NAME=")
		value = strings.Trim(value, "\"'")
		return strings.TrimSpace(value)
	}
	return ""
}

// RK3588 exposes the Mali GPU through a devfreq node. The compatible string
// is stable even when the marketing name is not present in sysfs.
func readGPU(sysRoot string) string {
	compatibles, _ := filepath.Glob(filepath.Join(sysRoot, "class/devfreq/*/device/of_node/compatible"))
	for _, path := range compatibles {
		compatible := strings.ToLower(readText(path))
		if strings.Contains(compatible, "rk3588-mali") || strings.Contains(compatible, "mali-valhall") {
			return "Mali-G610 MP4"
		}
	}
	for _, path := range compatibles {
		if strings.Contains(strings.ToLower(readText(path)), "mali") {
			return "Mali GPU"
		}
	}
	names, _ := filepath.Glob(filepath.Join(sysRoot, "class/devfreq/*/name"))
	for _, path := range names {
		if strings.Contains(strings.ToLower(readText(path)), "gpu") {
			return "GPU"
		}
	}
	return "未识别"
}
