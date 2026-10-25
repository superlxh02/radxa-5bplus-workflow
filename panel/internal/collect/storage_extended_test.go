package collect

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestAllMediaPartitionsAndBindMounts(t *testing.T) {
	c := fixture(t)
	usb := filepath.Join(c.cfg.SysRoot, "devices/pci/usb1/1-1/block/sda")
	if err := os.MkdirAll(usb, 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(usb, filepath.Join(c.cfg.SysRoot, "class/block/sda")); err != nil {
		t.Fatal(err)
	}
	for path, value := range map[string]string{
		"size": "2000000", "device/model": "USB test disk", "device/vendor": "Example", "device/serial": "test-serial",
		"removable": "1", "queue/logical_block_size": "512", "queue/physical_block_size": "4096",
	} {
		fixtureFile(t, usb, path, value)
	}
	for part, dev := range map[string]string{"sda1": "8:1", "sda2": "8:2"} {
		fixtureFile(t, c.cfg.SysRoot, "class/block/"+part+"/size", "900000")
		fixtureFile(t, c.cfg.SysRoot, "class/block/"+part+"/dev", dev)
	}
	fixtureFile(t, c.cfg.SysRoot, "class/block/nvme0n1/size", "4000000")
	fixtureFile(t, c.cfg.SysRoot, "class/block/loop0/size", "4000000")
	fixtureFile(t, c.cfg.SysRoot, "class/block/mmcblk0boot0/size", "1024")
	fixtureFile(t, c.cfg.RootMount, "run/udev/data/b8:1", "E:ID_FS_LABEL=My USB\nE:ID_FS_UUID=test-uuid\nE:ID_FS_TYPE=ext4\n")
	mountPath := filepath.Join(c.cfg.ProcRoot, "1/mountinfo")
	previous, _ := os.ReadFile(mountPath)
	if err := os.WriteFile(mountPath, append(previous, []byte("4 1 8:1 / /media/USB rw - ext4 /dev/sda1 rw\n5 1 8:1 /folder /mnt/bind rw - ext4 /dev/sda1 rw\n")...), 0644); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(c.cfg.RootMount, "media/USB"), 0755); err != nil {
		t.Fatal(err)
	}
	disks := c.storageIdentity()
	if len(disks) != 4 || disks[0].Name != "系统盘" || disks[1].Name != "数据盘" {
		t.Fatalf("missing media or duplicate bind: %+v", disks)
	}
	var found Storage
	for _, disk := range disks {
		if disk.ID == "sda" {
			found = disk
		}
		if strings.HasPrefix(disk.ID, "loop") || strings.Contains(disk.ID, "boot") {
			t.Fatalf("not an independent medium: %+v", disk)
		}
	}
	if found.Kind != "USB" || !found.Removable || found.PhysicalBlock != 4096 || len(found.Partitions) != 2 {
		t.Fatalf("bad USB details: %+v", found)
	}
	p := found.Partitions[0]
	if len(p.Mounts) != 2 || p.Label != "My USB" || p.UUID != "test-uuid" || p.Total == 0 {
		t.Fatalf("partition details %+v", p)
	}
	if len(found.Partitions[1].Mounts) != 0 || found.Partitions[1].Total != 0 {
		t.Fatal("unmounted partition must remain unmounted")
	}
	if err := os.Remove(filepath.Join(c.cfg.SysRoot, "class/block/nvme0n1/size")); err != nil {
		t.Fatal(err)
	}
	if len(c.storageIdentity()) != 3 {
		t.Fatal("removed medium remains in refreshed inventory")
	}
}

func TestWholeMediumFilesystemThroughUUIDAlias(t *testing.T) {
	c := fixture(t)
	fixtureFile(t, c.cfg.SysRoot, "class/block/sda/size", "2000000")
	fixtureFile(t, c.cfg.SysRoot, "class/block/sda/dev", "8:0")
	fixtureFile(t, c.cfg.RootMount, "run/udev/data/b8:0", "E:ID_FS_LABEL=Whole USB\nE:ID_FS_UUID=whole-medium-uuid\nE:ID_FS_TYPE=ext4\n")
	// No sda1 exists: the filesystem occupies sda itself, and the mount
	// source uses a stable alias rather than the canonical /dev/sda name.
	fixtureFile(t, c.cfg.ProcRoot, "1/mountinfo", "4 1 8:0 / /media/Whole\\040USB rw - ext4 /dev/disk/by-uuid/whole-medium-uuid rw\n")
	if err := os.MkdirAll(filepath.Join(c.cfg.RootMount, "media/Whole USB"), 0755); err != nil {
		t.Fatal(err)
	}
	disks := c.storageIdentity()
	if len(disks) != 3 {
		t.Fatalf("UUID alias must not hide or duplicate a medium: %+v", disks)
	}
	for _, disk := range disks {
		if disk.ID != "sda" {
			continue
		}
		if disk.Mount != "/media/Whole USB" || len(disk.Partitions) != 1 {
			t.Fatalf("whole-medium filesystem must be browsable: %+v", disk)
		}
		part := disk.Partitions[0]
		if part.Device != "/dev/sda" || part.UUID != "whole-medium-uuid" || part.Label != "Whole USB" || part.Filesystem != "ext4" || part.Capacity != disk.Capacity || part.Total == 0 || len(part.Mounts) != 1 || part.Mounts[0] != disk.Mount {
			t.Fatalf("whole-medium alias lost filesystem details: %+v", part)
		}
		return
	}
	t.Fatal("whole medium was omitted")
}

func TestFullFilesystemMountBeatsShorterBindMount(t *testing.T) {
	c := fixture(t)
	fixtureFile(t, c.cfg.SysRoot, "class/block/sda/size", "2000000")
	fixtureFile(t, c.cfg.SysRoot, "class/block/sda/dev", "8:0")
	fixtureFile(t, c.cfg.SysRoot, "class/block/sda1/size", "1800000")
	fixtureFile(t, c.cfg.SysRoot, "class/block/sda1/dev", "8:1")
	const full = "/media/a-much-longer-USB-mount"
	// The subdirectory bind appears first and has a shorter target. Neither
	// ordering nor path length may make it the medium's default browse root.
	fixtureFile(t, c.cfg.ProcRoot, "1/mountinfo", "4 1 8:1 /folder /m rw - ext4 /dev/sda1 rw\n5 1 8:1 / "+full+" rw - ext4 /dev/sda1 rw\n6 1 8:1 / "+full+" rw - ext4 /dev/disk/by-uuid/usb-uuid rw\n")
	if err := os.MkdirAll(filepath.Join(c.cfg.RootMount, strings.TrimPrefix(full, "/")), 0755); err != nil {
		t.Fatal(err)
	}
	for _, disk := range c.storageIdentity() {
		if disk.ID != "sda" {
			continue
		}
		if disk.Mount != full || disk.Total == 0 || len(disk.Partitions) != 1 {
			t.Fatalf("short bind hid the full filesystem mount: %+v", disk)
		}
		mounts := disk.Partitions[0].Mounts
		if len(mounts) != 2 || mounts[0] != "/m" || mounts[1] != full {
			t.Fatalf("bind targets must remain available without duplicates: %+v", mounts)
		}
		return
	}
	t.Fatal("partitioned medium was omitted")
}
