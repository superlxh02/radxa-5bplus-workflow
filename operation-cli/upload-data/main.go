// upload-data transfers a file or directory as an independent timestamped SFTP copy.
package main

import (
	"context"
	"flag"
	"fmt"
	"io/fs"
	"os"
	"os/signal"
	"path"
	"path/filepath"
	"radxa-tools/internal/remote"
	"strings"
	"time"
)

// Double-quoted SFTP operands protect literal glob characters. Backslashes and
// double quotes still need escaping for the SFTP command parser (not a shell).
func sftpQuote(s string) (string, error) {
	if strings.ContainsAny(s, "\x00\r\n") {
		return "", fmt.Errorf("SFTP 路径不能包含换行或 NUL: %q", s)
	}
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range s {
		if r == '\\' {
			b.WriteString(`\\`)
			continue
		}
		if r == '"' {
			b.WriteByte('\\')
		}
		b.WriteRune(r)
	}
	b.WriteByte('"')
	return b.String(), nil
}

type manifest struct {
	Commands           []string
	Files, Dirs, Links int
	Bytes              int64
}

func plan(source, parent, name string) (manifest, string, error) {
	var m manifest
	final := path.Join(parent, name)
	staging := path.Join(parent, "."+name+".partial")
	add := func(verb string, operands ...string) error {
		parts := []string{verb}
		for _, s := range operands {
			q, err := sftpQuote(s)
			if err != nil {
				return err
			}
			parts = append(parts, q)
		}
		m.Commands = append(m.Commands, strings.Join(parts, " "))
		return nil
	}
	// mkdir -p using only the SFTP subsystem, including SFTP-only accounts.
	current := "/"
	for _, part := range strings.Split(strings.Trim(parent, "/"), "/") {
		if part == "" {
			continue
		}
		current = path.Join(current, part)
		if err := add("-mkdir", current); err != nil {
			return m, "", err
		}
	}
	if err := add("mkdir", staging); err != nil {
		return m, "", err
	}
	if err := add("chmod 700", staging); err != nil {
		return m, "", err
	}
	info, err := os.Lstat(source)
	if err != nil {
		return m, "", err
	}
	type dirMode struct {
		dest string
		mode fs.FileMode
	}
	var dirs []dirMode
	err = filepath.WalkDir(source, func(local string, d fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		rel, err := filepath.Rel(source, local)
		if err != nil {
			return err
		}
		dest := staging
		if !info.IsDir() {
			dest = path.Join(staging, filepath.Base(source))
		} else if rel != "." {
			dest = path.Join(staging, filepath.ToSlash(rel))
		}
		fi, err := d.Info()
		if err != nil {
			return err
		}
		if d.IsDir() {
			m.Dirs++
			if rel != "." {
				if err := add("mkdir", dest); err != nil {
					return err
				}
			}
			dirs = append(dirs, dirMode{dest, fi.Mode()})
			return nil
		}
		if fi.Mode()&os.ModeSymlink != 0 {
			link, err := os.Readlink(local)
			if err != nil {
				return err
			}
			m.Links++
			return add("ln -s", link, dest)
		}
		if !fi.Mode().IsRegular() {
			return fmt.Errorf("不支持特殊文件 %s（设备/套接字/FIFO）；尚未开始上传", local)
		}
		// Catch unreadable source files before creating anything remotely.
		f, err := os.Open(local)
		if err != nil {
			return err
		}
		_ = f.Close()
		m.Files++
		m.Bytes += fi.Size()
		return add("put -p", local, dest)
	})
	if err != nil {
		return m, "", err
	}
	// Apply directory modes after their contents, so read-only source directories work.
	for i := len(dirs) - 1; i >= 0; i-- {
		if err := add(fmt.Sprintf("chmod %o", dirs[i].mode.Perm()), dirs[i].dest); err != nil {
			return m, "", err
		}
	}
	if err := add("rename", staging, final); err != nil {
		return m, "", err
	}
	m.Commands = append(m.Commands, "bye")
	return m, final, nil
}

func run(ctx context.Context) error {
	var c remote.Config
	c.Flags(flag.CommandLine)
	source := flag.String("source", "", "本地文件或目录路径（必填）")
	parent := flag.String("path", "", "服务器存放上传副本的绝对父目录（必填）")
	dry := flag.Bool("dry-run", false, "只显示计划，不连接/写入服务器")
	flag.Parse()
	if flag.NArg() != 0 {
		return fmt.Errorf("不接受位置参数；使用 --help 查看用法")
	}
	if err := c.Validate(); err != nil {
		return err
	}
	if *source == "" || *parent == "" {
		return fmt.Errorf("必须提供 --source 本地路径 和 --path 远端父目录")
	}
	if !path.IsAbs(*parent) {
		return fmt.Errorf("path 必须是服务器绝对路径（不展开 ~）")
	}
	local, err := filepath.Abs(*source)
	if err != nil {
		return err
	}
	local = filepath.Clean(local)
	base := filepath.Base(local)
	if base == "/" || base == "." {
		base = "root"
	}
	name := base + "-" + time.Now().Format("20060102-150405.000000000-0700")
	m, final, err := plan(local, path.Clean(*parent), name)
	if err != nil {
		return err
	}
	fmt.Printf("SFTP 上传：%s → %s@%s:%d:%s\n", local, c.User, c.Host, c.Port, final)
	fmt.Printf("%d 个文件，%d 个目录，%d 个符号链接，%.2f MiB\n", m.Files, m.Dirs, m.Links, float64(m.Bytes)/1048576)
	if *dry {
		fmt.Println("仅预览，未连接服务器：")
		fmt.Println(strings.Join(m.Commands, "\n"))
		return nil
	}
	started := time.Now()
	cmd := c.SFTPCommand(ctx)
	cmd.Stdin = strings.NewReader(strings.Join(m.Commands, "\n") + "\n")
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err := cmd.Run(); err != nil {
		return fmt.Errorf("SFTP 未完成；远端可能保留 .%s.partial，不会标记为成功: %w", name, err)
	}
	fmt.Printf("上传完成：%s（耗时 %s）\n", final, time.Since(started).Round(time.Millisecond))
	return nil
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	if err := run(ctx); err != nil {
		fmt.Fprintln(os.Stderr, "上传失败：", err)
		os.Exit(1)
	}
}
