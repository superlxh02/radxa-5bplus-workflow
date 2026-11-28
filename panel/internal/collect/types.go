// Package collect reads host Linux interfaces without spawning polling commands.
package collect

import "time"

type Config struct{ ProcRoot, SysRoot, RootMount, DataMount string }
type Core struct {
	ID           int     `json:"id"`
	Model        string  `json:"model"`
	Usage        float64 `json:"usage"`
	FrequencyMHz float64 `json:"frequencyMHz"`
	MinMHz       float64 `json:"minMHz"`
	MaxMHz       float64 `json:"maxMHz"`
	Policy       string  `json:"policy"`
	Governor     string  `json:"governor"`
	Online       bool    `json:"online"`
}
type CPU struct {
	Model        string     `json:"model"`
	Architecture string     `json:"architecture"`
	Usage        float64    `json:"usage"`
	Cores        []Core     `json:"cores"`
	Load         [3]float64 `json:"load"`
	User         float64    `json:"user"`
	System       float64    `json:"system"`
	IOWait       float64    `json:"iowait"`
	Idle         float64    `json:"idle"`
}
type Memory struct {
	Total     uint64 `json:"total"`
	Available uint64 `json:"available"`
	Used      uint64 `json:"used"`
	Cached    uint64 `json:"cached"`
	SwapTotal uint64 `json:"swapTotal"`
	SwapUsed  uint64 `json:"swapUsed"`
}
type Storage struct {
	SpaceAvailable bool        `json:"spaceAvailable"`
	ID             string      `json:"id"`
	Name           string      `json:"name"`
	Kind           string      `json:"kind"`
	Model          string      `json:"model"`
	Manufacturer   string      `json:"manufacturer"`
	Mount          string      `json:"mount"`
	Device         string      `json:"device"`
	Capacity       uint64      `json:"capacity"`
	Total          uint64      `json:"total"`
	Used           uint64      `json:"used"`
	Available      uint64      `json:"available"`
	ReadBps        float64     `json:"readBps"`
	WriteBps       float64     `json:"writeBps"`
	BusMode        string      `json:"busMode"`
	Serial         string      `json:"serial"`
	Firmware       string      `json:"firmware"`
	Interface      string      `json:"interface"`
	Removable      bool        `json:"removable"`
	Rotational     bool        `json:"rotational"`
	ReadOnly       bool        `json:"readOnly"`
	LogicalBlock   uint64      `json:"logicalBlockBytes"`
	PhysicalBlock  uint64      `json:"physicalBlockBytes"`
	ReadBytes      uint64      `json:"readBytes"`
	WrittenBytes   uint64      `json:"writtenBytes"`
	Partitions     []Partition `json:"partitions"`
}
type Partition struct {
	SpaceAvailable bool     `json:"spaceAvailable"`
	Device         string   `json:"device"`
	Name           string   `json:"name"`
	Label          string   `json:"label"`
	UUID           string   `json:"uuid"`
	Filesystem     string   `json:"filesystem"`
	Capacity       uint64   `json:"capacity"`
	Total          uint64   `json:"total"`
	Used           uint64   `json:"used"`
	Available      uint64   `json:"available"`
	ReadOnly       bool     `json:"readOnly"`
	Mounts         []string `json:"mounts"`
}
type Network struct {
	Name      string  `json:"name"`
	Address   string  `json:"address"`
	RxBps     float64 `json:"rxBps"`
	TxBps     float64 `json:"txBps"`
	SpeedMbps float64 `json:"speedMbps"`
	Up        bool    `json:"up"`
	Physical  bool    `json:"physical"`
}
type Sensor struct {
	Name        string  `json:"name"`
	Type        string  `json:"type"`
	Temperature float64 `json:"temperature"`
}
type Thermal struct {
	Sensors        []Sensor `json:"sensors"`
	PWMPercent     *float64 `json:"pwmPercent"`
	FanState       *int     `json:"fanState"`
	FanMax         *int     `json:"fanMax"`
	RPM            *int     `json:"rpm"`
	StartThreshold *float64 `json:"startThreshold"`
	Policy         string   `json:"policy"`
}
type Device struct {
	Model  string `json:"model"`
	GPU    string `json:"gpu"`
	Distro string `json:"distro"`
	Kernel string `json:"kernel"`
}
type History struct {
	Time        string  `json:"time"`
	CPU         float64 `json:"cpu"`
	RxBps       float64 `json:"rxBps"`
	TxBps       float64 `json:"txBps"`
	Temperature float64 `json:"temperature"`
}
type Snapshot struct {
	SampleTime   string          `json:"sampleTime"`
	Device       Device          `json:"device"`
	CPU          CPU             `json:"cpu"`
	Memory       Memory          `json:"memory"`
	Storage      []Storage       `json:"storage"`
	Network      []Network       `json:"network"`
	Thermal      Thermal         `json:"thermal"`
	Uptime       float64         `json:"uptime"`
	Hostname     string          `json:"hostname"`
	Capabilities map[string]bool `json:"capabilities"`
	History      []History       `json:"history"`
	Warnings     []string        `json:"warnings"`
}
type Process struct {
	PID       int     `json:"pid"`
	PPID      int     `json:"ppid"`
	Name      string  `json:"name"`
	User      string  `json:"user"`
	UID       int     `json:"uid"`
	CPU       float64 `json:"cpu"`
	Memory    uint64  `json:"memory"`
	Threads   int     `json:"threads"`
	Category  string  `json:"category"`
	StartTime uint64  `json:"startTime"`
	Reason    string  `json:"reason"`
}
type Thread struct {
	TID   int     `json:"tid"`
	Name  string  `json:"name"`
	CPU   float64 `json:"cpu"`
	State string  `json:"state"`
}
type cpuCounter struct {
	values [8]uint64
	total  uint64
}
type ioCounter struct {
	a, b uint64
	at   time.Time
}
type procCounter struct {
	start, ticks uint64
	at           time.Time
}
type procRecord struct {
	pid, ppid, threads       int
	name, state              string
	flags, ticks, start, rss uint64
}
