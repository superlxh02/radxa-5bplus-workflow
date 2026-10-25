// sync-data creates independent, timestamped backups without deleting remote data.
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"os/exec"
	"os/signal"
	"path"
	"path/filepath"
	"radxa-tools/internal/remote"
	"strings"
	"time"
)

type options struct {
	Connection remote.Config
	Path, Dest string
	DryRun     bool
}

func sourceName(p string) string {
	n := path.Base(path.Clean(p))
	if n == "/" || n == "." {
		n = "root"
	}
	return strings.Map(func(r rune) rune {
		if r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9' || r == '-' || r == '_' || r == '.' {
			return r
		}
		return '_'
	}, n)
}

func backup(ctx context.Context, o options) error {
	preCtx, cancel := context.WithTimeout(ctx, 25*time.Second)
	q := remote.Quote(o.Path)
	pre := o.Connection.Command(preCtx, "test -d "+q+" && test -r "+q+" && command -v rsync >/dev/null")
	pre.Stderr = os.Stderr
	err := pre.Run()
	cancel()
	if err != nil {
		return fmt.Errorf("SSH/源目录/远端 rsync 检查失败: %w", err)
	}
	stamp := time.Now().Format("20060102-150405.000000000-0700")
	name := sourceName(o.Path) + "-" + stamp
	final := filepath.Join(o.Dest, name)
	staging := filepath.Join(o.Dest, "."+name+".partial")
	args := []string{"-rlptH", "--stats", "--progress", "--timeout=120", "-e", o.Connection.RsyncShell()}
	if o.DryRun {
		args = append(args, "--dry-run", "--itemize-changes", "--", o.Connection.Source(o.Path), final+string(os.PathSeparator))
		fmt.Printf("预览：%s → %s（不创建备份）\n", o.Path, final)
		cmd := exec.CommandContext(ctx, "rsync", args...)
		cmd.Stdout = os.Stdout
		cmd.Stderr = os.Stderr
		return cmd.Run()
	}
	if err = os.MkdirAll(o.Dest, 0700); err != nil {
		return err
	}
	// Home backups contain credentials; keep the containing directory private.
	if err = os.Chmod(o.Dest, 0700); err != nil {
		return err
	}
	if err = os.Mkdir(staging, 0700); err != nil {
		return err
	}
	log, err := os.OpenFile(final+".log", os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	defer log.Close()
	started := time.Now()
	fmt.Printf("备份开始：%s@%s:%s → %s\n", o.Connection.User, o.Connection.Host, o.Path, final)
	args = append(args, "--", o.Connection.Source(o.Path), staging+string(os.PathSeparator))
	cmd := exec.CommandContext(ctx, "rsync", args...)
	cmd.Stdout = io.MultiWriter(os.Stdout, log)
	cmd.Stderr = io.MultiWriter(os.Stderr, log)
	if err = cmd.Run(); err != nil {
		return fmt.Errorf("备份未完成，保留在 %s，日志 %s.log: %w", staging, final, err)
	}
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if _, err = os.Lstat(final); !os.IsNotExist(err) {
		return fmt.Errorf("目标已存在或不可检查，保留未完成目录: %s", final)
	}
	if err = os.Rename(staging, final); err != nil {
		return err
	}
	meta := map[string]any{"status": "complete", "host": o.Connection.Host, "ssh_port": o.Connection.Port, "user": o.Connection.User, "remote_path": o.Path, "destination": final, "started_at": started.Format(time.RFC3339Nano), "finished_at": time.Now().Format(time.RFC3339Nano), "method": "rsync -rlptH over SSH; independent full copy"}
	b, _ := json.MarshalIndent(meta, "", "  ")
	if err = os.WriteFile(final+".json", append(b, '\n'), 0600); err != nil {
		return fmt.Errorf("数据已完成，但备份元数据写入失败: %w", err)
	}
	fmt.Printf("备份完成：%s（耗时 %s）\n", final, time.Since(started).Round(time.Second))
	return nil
}

func run(ctx context.Context) error {
	var o options
	o.Connection.Flags(flag.CommandLine)
	flag.StringVar(&o.Path, "path", "/home/dev-lxh", "远端绝对目录路径，包含全部隐藏文件/子目录")
	flag.StringVar(&o.Dest, "dest", remote.DefaultDestination(), "本地备份父目录；默认项目 backup/data")
	flag.BoolVar(&o.DryRun, "dry-run", false, "仅预览，不写入备份目录")
	interval := flag.Duration("interval", 0, "周期，如 30m、6h、24h；0 为单次")
	count := flag.Int("count", 0, "周期执行次数，0 为持续运行；未设置 interval 时只执行一次")
	flag.Parse()
	if flag.NArg() != 0 {
		return fmt.Errorf("不接受位置参数；使用 --help 查看用法")
	}
	if err := o.Connection.Validate(); err != nil {
		return err
	}
	if !path.IsAbs(o.Path) || strings.ContainsAny(o.Path, "\x00\r\n") {
		return fmt.Errorf("path 必须是远端绝对目录路径，不能包含换行/NUL")
	}
	o.Path = path.Clean(o.Path)
	if o.Dest == "" {
		return fmt.Errorf("无法定位项目 backup/data，请指定 --dest")
	}
	var err error
	o.Dest, err = filepath.Abs(o.Dest)
	if err != nil {
		return err
	}
	if *interval < 0 || *count < 0 {
		return fmt.Errorf("interval、count 不能为负数")
	}
	if *interval == 0 && *count > 1 {
		return fmt.Errorf("count > 1 必须提供 interval")
	}
	if o.DryRun && *interval != 0 {
		return fmt.Errorf("dry-run 不支持周期模式")
	}
	for n := 1; ; n++ {
		if err := backup(ctx, o); err != nil {
			return err
		}
		if *interval == 0 || *count > 0 && n >= *count {
			return nil
		}
		fmt.Printf("下次备份将在 %s 后开始；Ctrl+C 停止。\n", *interval)
		timer := time.NewTimer(*interval)
		select {
		case <-ctx.Done():
			timer.Stop()
			return ctx.Err()
		case <-timer.C:
		}
	}
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	if err := run(ctx); err != nil {
		fmt.Fprintln(os.Stderr, "备份失败：", err)
		os.Exit(1)
	}
}
