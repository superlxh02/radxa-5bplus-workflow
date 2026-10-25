package collect

import (
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"time"
)

type mountEntry struct{ target, source, fs, root, options, majorMinor string }

func unescapeMount(v string) string {
	return strings.NewReplacer(`\040`, " ", `\011`, "\t", `\012`, "\n", `\134`, "\\").Replace(v)
}
func parseMountInfo(s string) []mountEntry {
	out := []mountEntry{}
	for _, line := range strings.Split(s, "\n") {
		left, right, ok := strings.Cut(line, " - ")
		if !ok {
			continue
		}
		a := strings.Fields(left)
		b := strings.Fields(right)
		if len(a) < 6 || len(b) < 2 {
			continue
		}
		out = append(out, mountEntry{target: unescapeMount(a[4]), source: unescapeMount(b[1]), fs: b[0], root: unescapeMount(a[3]), options: a[5], majorMinor: a[2]})
	}
	return out
}

var partitionPatterns = []*regexp.Regexp{regexp.MustCompile(`^(mmcblk[0-9]+)p[0-9]+$`), regexp.MustCompile(`^(nvme[0-9]+n[0-9]+)p[0-9]+$`), regexp.MustCompile(`^((?:sd|hd|vd|xvd)[a-z]+)[0-9]+$`)}

func parentBlock(device string) string {
	for _, pattern := range partitionPatterns {
		if m := pattern.FindStringSubmatch(device); len(m) == 2 {
			return m[1]
		}
	}
	return device
}
func (c *Collector) hostMounts() []mountEntry {
	mounts := parseMountInfo(readText(filepath.Join(c.cfg.ProcRoot, "1/mountinfo")))
	if len(mounts) == 0 {
		for _, line := range strings.Split(readText(filepath.Join(c.cfg.ProcRoot, "mounts")), "\n") {
			f := strings.Fields(line)
			if len(f) > 2 {
				mounts = append(mounts, mountEntry{target: unescapeMount(f[1]), source: unescapeMount(f[0]), fs: f[2], root: "/"})
			}
		}
	}
	return mounts
}
func readProperties(path, prefix string) map[string]string {
	out := map[string]string{}
	for _, line := range strings.Split(readText(path), "\n") {
		if prefix != "" {
			if !strings.HasPrefix(line, prefix) {
				continue
			}
			line = strings.TrimPrefix(line, prefix)
		}
		k, v, ok := strings.Cut(line, "=")
		if ok {
			out[k] = v
		}
	}
	return out
}
func firstText(paths ...string) string {
	for _, path := range paths {
		if value := readText(path); value != "" {
			return value
		}
	}
	return ""
}

var physicalBlockPattern = regexp.MustCompile(`^(mmcblk[0-9]+|nvme[0-9]+n[0-9]+|(?:sd|hd|vd|xvd)[a-z]+)$`)

func physicalBlockName(name string) bool { return physicalBlockPattern.MatchString(name) }
func (c *Collector) mountPath(target string) string {
	if target == "/data" {
		return c.cfg.DataMount
	}
	if strings.HasPrefix(target, "/data/") {
		return filepath.Join(c.cfg.DataMount, strings.TrimPrefix(target, "/data/"))
	}
	return filepath.Join(c.cfg.RootMount, strings.TrimPrefix(target, "/"))
}
func (c *Collector) storageIdentity() []Storage {
	mounts := c.hostMounts()
	entries, _ := os.ReadDir(filepath.Join(c.cfg.SysRoot, "class/block"))
	names := map[string]bool{}
	for _, entry := range entries {
		names[entry.Name()] = true
	}
	// Fixtures and reduced sysfs mounts can still expose the currently mounted disks.
	for _, mount := range mounts {
		if strings.HasPrefix(mount.source, "/dev/") {
			names[parentBlock(filepath.Base(mount.source))] = true
			names[filepath.Base(mount.source)] = true
		}
	}
	disks := []string{}
	for name := range names {
		if physicalBlockName(name) {
			disks = append(disks, name)
		}
	}
	sort.Strings(disks)
	out := []Storage{}
	for _, device := range disks {
		base := filepath.Join(c.cfg.SysRoot, "class/block", device)
		capacity := number(filepath.Join(base, "size")) * 512
		if capacity == 0 {
			continue
		}
		kind := readText(filepath.Join(base, "device/type"))
		transport := "block"
		switch strings.ToUpper(kind) {
		case "SD":
			kind = "microSD"
			transport = "MMC"
		case "MMC":
			kind = "eMMC"
			transport = "MMC"
		default:
			real, _ := filepath.EvalSymlinks(base)
			switch {
			case strings.Contains(real, "/usb"):
				kind = "USB"
				transport = "USB"
			case strings.HasPrefix(device, "nvme"):
				kind = "NVMe"
				transport = "PCIe"
			case strings.HasPrefix(device, "vd") || strings.HasPrefix(device, "xvd"):
				kind = "虚拟磁盘"
				transport = "virtio"
			default:
				kind = "磁盘"
				transport = "SCSI / SATA"
			}
		}
		disk := Storage{ID: device, Name: device, Kind: kind, Interface: transport, Model: firstText(filepath.Join(base, "device/name"), filepath.Join(base, "device/model")), Manufacturer: firstText(filepath.Join(base, "device/manfid"), filepath.Join(base, "device/vendor")), Serial: firstText(filepath.Join(base, "device/serial"), filepath.Join(base, "device/cid")), Firmware: firstText(filepath.Join(base, "device/fwrev"), filepath.Join(base, "device/rev")), Device: "/dev/" + device, Capacity: capacity, Removable: number(filepath.Join(base, "removable")) == 1, Rotational: number(filepath.Join(base, "queue/rotational")) == 1, ReadOnly: number(filepath.Join(base, "ro")) == 1, LogicalBlock: number(filepath.Join(base, "queue/logical_block_size")), PhysicalBlock: number(filepath.Join(base, "queue/physical_block_size")), Partitions: []Partition{}}
		props := readProperties(filepath.Join(c.cfg.RootMount, "run/udev/data/b"+readText(filepath.Join(base, "dev"))), "E:")
		if disk.Serial == "" {
			disk.Serial = props["ID_SERIAL_SHORT"]
		}
		if disk.Model == "" {
			disk.Model = props["ID_MODEL"]
		}
		if disk.Manufacturer == "" {
			disk.Manufacturer = props["ID_VENDOR"]
		}
		if transport == "USB" {
			if real, e := filepath.EvalSymlinks(base); e == nil {
				for depth := 0; depth < 16; depth++ {
					if speed := readText(filepath.Join(real, "speed")); speed != "" {
						disk.BusMode = "USB " + speed + " Mbps"
						break
					}
					parent := filepath.Dir(real)
					if parent == real || parent == c.cfg.SysRoot {
						break
					}
					real = parent
				}
			}
		}
		if transport == "PCIe" {
			speed := readText(filepath.Join(base, "device/current_link_speed"))
			width := readText(filepath.Join(base, "device/current_link_width"))
			if speed != "" {
				disk.BusMode = speed
				if width != "" {
					disk.BusMode += " ×" + width
				}
			}
		}
		candidates := []string{}
		for name := range names {
			if name != device && parentBlock(name) == device {
				candidates = append(candidates, name)
			}
		}
		sort.Strings(candidates)
		// A filesystem may occupy the whole medium without a partition table.
		for _, mount := range mounts {
			if mount.source == "/dev/"+device || mount.majorMinor != "" && mount.majorMinor == readText(filepath.Join(base, "dev")) {
				candidates = append([]string{device}, candidates...)
				break
			}
		}
		for _, part := range candidates {
			partBase := filepath.Join(c.cfg.SysRoot, "class/block", part)
			props := readProperties(filepath.Join(c.cfg.RootMount, "run/udev/data/b"+readText(filepath.Join(partBase, "dev"))), "E:")
			uevent := readProperties(filepath.Join(partBase, "uevent"), "")
			partition := Partition{Device: "/dev/" + part, Name: part, Label: props["ID_FS_LABEL"], UUID: props["ID_FS_UUID"], Filesystem: props["ID_FS_TYPE"], Capacity: number(filepath.Join(partBase, "size")) * 512, ReadOnly: number(filepath.Join(partBase, "ro")) == 1, Mounts: []string{}}
			if partition.Label == "" {
				partition.Label = uevent["PARTNAME"]
			}
			primary := ""
			primaryFull := false
			seenMounts := map[string]bool{}
			for _, mount := range mounts {
				if mount.source != partition.Device && !(mount.majorMinor != "" && mount.majorMinor == readText(filepath.Join(partBase, "dev"))) {
					continue
				}
				if !seenMounts[mount.target] {
					partition.Mounts = append(partition.Mounts, mount.target)
					seenMounts[mount.target] = true
				}
				if partition.Filesystem == "" {
					partition.Filesystem = mount.fs
				}
				full := mount.root == "/"
				if primary == "" || full && !primaryFull || full == primaryFull && len(mount.target) < len(primary) {
					primary = mount.target
					primaryFull = full
				}
			}
			sort.Strings(partition.Mounts)
			if primary != "" {
				var err error
				partition.Total, partition.Used, partition.Available, err = filesystemSpace(c.mountPath(primary))
				partition.SpaceAvailable = err == nil
			}
			disk.Partitions = append(disk.Partitions, partition)
			if primary != "" && (disk.Mount == "" || primary == "/" || disk.Mount != "/" && primary == "/data") {
				disk.Mount = primary
				disk.Total = partition.Total
				disk.Used = partition.Used
				disk.Available = partition.Available
				disk.SpaceAvailable = partition.SpaceAvailable
				if primary == "/" {
					disk.Name = "系统盘"
				} else if primary == "/data" {
					disk.Name = "数据盘"
				}
			}
		}
		out = append(out, disk)
	}
	sort.SliceStable(out, func(i, j int) bool {
		rank := func(d Storage) int {
			if d.Mount == "/" {
				return 0
			}
			if d.Mount == "/data" {
				return 1
			}
			return 2
		}
		return rank(out[i]) < rank(out[j])
	})
	return out
}
func filesystemSpace(path string) (total, used, available uint64, err error) {
	var stat syscall.Statfs_t
	if err = syscall.Statfs(path, &stat); err != nil {
		return
	}
	block := uint64(stat.Bsize)
	total = stat.Blocks * block
	available = stat.Bavail * block
	free := stat.Bfree * block
	if free <= total {
		used = total - free
	}
	return
}
func diskCounters(s string) map[string][2]uint64 {
	out := map[string][2]uint64{}
	for _, line := range strings.Split(s, "\n") {
		f := strings.Fields(line)
		if len(f) < 10 {
			continue
		}
		read, e1 := strconv.ParseUint(f[5], 10, 64)
		write, e2 := strconv.ParseUint(f[9], 10, 64)
		if e1 == nil && e2 == nil {
			out[f[2]] = [2]uint64{read * 512, write * 512}
		}
	}
	return out
}
func (c *Collector) readStorage(now time.Time) []Storage {
	if len(c.storage) == 0 || now.Sub(c.storageAt) >= 10*time.Second {
		c.storage = c.storageIdentity()
		c.storageAt = now
	}
	out := append([]Storage{}, c.storage...)
	counters := diskCounters(readText(filepath.Join(c.cfg.ProcRoot, "diskstats")))
	liveKeys := make(map[string]bool, len(out))
	for i := range out {
		device := parentBlock(filepath.Base(out[i].Device))
		counter, ok := counters[device]
		if !ok {
			counter, ok = counters[filepath.Base(out[i].Device)]
		}
		if !ok {
			continue
		}
		out[i].ReadBytes = counter[0]
		out[i].WrittenBytes = counter[1]
		key := "disk:" + device
		liveKeys[key] = true
		previous, known := c.previousIO[key]
		if known {
			out[i].ReadBps = counterRate(counter[0], previous.a, now.Sub(previous.at))
			out[i].WriteBps = counterRate(counter[1], previous.b, now.Sub(previous.at))
		}
		c.previousIO[key] = ioCounter{counter[0], counter[1], now}
	}
	for key := range c.previousIO {
		if strings.HasPrefix(key, "disk:") && !liveKeys[key] {
			delete(c.previousIO, key)
		}
	}
	return out
}
func (c *Collector) readUsers() {
	b, e := os.ReadFile(filepath.Join(c.cfg.RootMount, "etc/passwd"))
	if e != nil {
		return
	}
	for _, line := range strings.Split(string(b), "\n") {
		f := strings.Split(line, ":")
		if len(f) < 4 {
			continue
		}
		id, e := strconv.Atoi(f[2])
		if e == nil {
			c.users[id] = f[0]
		}
	}
}
