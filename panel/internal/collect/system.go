package collect

import (
	"net"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
)

func (c *Collector) readNetwork(now time.Time) []Network {
	entries, _ := os.ReadDir(filepath.Join(c.cfg.SysRoot, "class/net"))
	out := make([]Network, 0, len(entries))
	addresses := map[string]string{}
	liveKeys := make(map[string]bool, len(entries))
	if interfaces, e := net.Interfaces(); e == nil {
		for _, iface := range interfaces {
			if aa, e := iface.Addrs(); e == nil {
				for _, a := range aa {
					ip, _, e := net.ParseCIDR(a.String())
					if e == nil && ip.To4() != nil {
						addresses[iface.Name] = ip.String()
						break
					}
				}
			}
		}
	}
	for _, entry := range entries {
		name := entry.Name()
		base := filepath.Join(c.cfg.SysRoot, "class/net", name)
		rx := number(filepath.Join(base, "statistics/rx_bytes"))
		tx := number(filepath.Join(base, "statistics/tx_bytes"))
		key := "net:" + name
		liveKeys[key] = true
		previous, known := c.previousIO[key]
		n := Network{Name: name, Address: addresses[name], SpeedMbps: floatNumber(filepath.Join(base, "speed")), Up: readText(filepath.Join(base, "operstate")) == "up"}
		if n.SpeedMbps < 0 {
			n.SpeedMbps = 0
		}
		_, err := os.Stat(filepath.Join(base, "device"))
		n.Physical = err == nil && !strings.HasPrefix(name, "veth")
		if known {
			n.RxBps = counterRate(rx, previous.a, now.Sub(previous.at))
			n.TxBps = counterRate(tx, previous.b, now.Sub(previous.at))
		}
		c.previousIO[key] = ioCounter{rx, tx, now}
		out = append(out, n)
	}
	for key := range c.previousIO {
		if strings.HasPrefix(key, "net:") && !liveKeys[key] {
			delete(c.previousIO, key)
		}
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Physical != out[j].Physical {
			return out[i].Physical
		}
		if out[i].Up != out[j].Up {
			return out[i].Up
		}
		return out[i].Name < out[j].Name
	})
	return out
}
func counterRate(now, old uint64, dt time.Duration) float64 {
	if now < old || dt <= 0 {
		return 0
	}
	return float64(now-old) / dt.Seconds()
}
func (c *Collector) readThermal() Thermal {
	result := Thermal{Sensors: []Sensor{}}
	zones, _ := filepath.Glob(filepath.Join(c.cfg.SysRoot, "class/thermal/thermal_zone*"))
	for _, zone := range zones {
		raw := readText(filepath.Join(zone, "temp"))
		value, e := strconv.ParseFloat(raw, 64)
		if e != nil || value < -273150 || value > 250000 {
			continue
		}
		typ := readText(filepath.Join(zone, "type"))
		result.Sensors = append(result.Sensors, Sensor{Name: filepath.Base(zone), Type: typ, Temperature: value / 1000})
		bindings, _ := filepath.Glob(filepath.Join(zone, "cdev*_trip_point"))
		for _, binding := range bindings {
			trip := readText(binding)
			if trip == "" {
				continue
			}
			link := strings.TrimSuffix(binding, "_trip_point")
			if readText(filepath.Join(link, "type")) != "pwm-fan" {
				continue
			}
			tempText := readText(filepath.Join(zone, "trip_point_"+trip+"_temp"))
			if v, e := strconv.ParseFloat(tempText, 64); e == nil {
				v /= 1000
				result.StartThreshold = &v
				result.Policy = readText(filepath.Join(zone, "policy"))
			}
		}
	}
	sort.SliceStable(result.Sensors, func(i, j int) bool {
		socI := strings.Contains(result.Sensors[i].Type, "soc")
		socJ := strings.Contains(result.Sensors[j].Type, "soc")
		if socI != socJ {
			return socI
		}
		return result.Sensors[i].Name < result.Sensors[j].Name
	})
	cooling, _ := filepath.Glob(filepath.Join(c.cfg.SysRoot, "class/thermal/cooling_device*"))
	for _, device := range cooling {
		if readText(filepath.Join(device, "type")) == "pwm-fan" {
			if v, e := strconv.Atoi(readText(filepath.Join(device, "cur_state"))); e == nil {
				result.FanState = &v
			}
			if v, e := strconv.Atoi(readText(filepath.Join(device, "max_state"))); e == nil {
				result.FanMax = &v
			}
		}
	}
	hwmons, _ := filepath.Glob(filepath.Join(c.cfg.SysRoot, "class/hwmon/hwmon*"))
	for _, hw := range hwmons {
		name := strings.ToLower(readText(filepath.Join(hw, "name")))
		if !strings.Contains(name, "pwm") && !strings.Contains(name, "fan") {
			continue
		}
		if v, e := strconv.ParseFloat(readText(filepath.Join(hw, "pwm1")), 64); e == nil && v >= 0 && v <= 255 {
			v = v / 255 * 100
			result.PWMPercent = &v
		}
		if v, e := strconv.Atoi(readText(filepath.Join(hw, "fan1_input"))); e == nil && v >= 0 {
			result.RPM = &v
		}
	}
	return result
}
