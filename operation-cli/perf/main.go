// Command rk5b+_perf is the AI-friendly front end for the rkperf runner.
//
// It intentionally contains no parsing rules: the board-side runner produces
// the normalized result, this binary bootstraps it over SSH and renders it.
package main

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"context"
	"crypto/sha256"
	"embed"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"

	"radxa-tools/internal/remote"
)

//go:embed runner/*.py
var runnerFS embed.FS

const version = "1.0.0"

type app struct {
	remote  remote.Config
	json    bool
	ndjson  bool
	raw     bool
	noColor bool
	detach  bool
	timeout time.Duration
	runner  string // remote runner directory, for tests/advanced use
}

type rpcError struct {
	Code    string
	Message string
}

func (e *rpcError) Error() string { return e.Message }

type rpcResponse struct {
	Schema string          `json:"schema"`
	OK     bool            `json:"ok"`
	Result json.RawMessage `json:"result"`
	Error  string          `json:"error"`
	Code   string          `json:"code"`
}

type metric struct {
	Label string `json:"label"`
	Value any    `json:"value"`
	Unit  string `json:"unit"`
	Help  string `json:"help"`
}

type finding struct {
	Severity   string   `json:"severity"`
	Confidence string   `json:"confidence"`
	Title      string   `json:"title"`
	Detail     string   `json:"detail"`
	Evidence   []string `json:"evidence"`
	Suggestion string   `json:"suggestion"`
}

type artifact struct {
	Name  string `json:"name"`
	Label string `json:"label"`
	Size  int64  `json:"size"`
	Mime  string `json:"mime"`
	Text  bool   `json:"text"`
}

type summary struct {
	Schema       string                      `json:"schema"`
	JobID        string                      `json:"jobId"`
	Tool         string                      `json:"tool"`
	ToolName     string                      `json:"toolName"`
	Mode         string                      `json:"mode"`
	Status       string                      `json:"status"`
	Headline     string                      `json:"headline"`
	Target       map[string]any              `json:"target"`
	Metrics      []metric                    `json:"metrics"`
	Findings     []finding                   `json:"findings"`
	Timeline     []map[string]any            `json:"timeline"`
	Tables       map[string][]map[string]any `json:"tables"`
	Artifacts    []artifact                  `json:"artifacts"`
	NextCommands []string                    `json:"nextCommands"`
	Notes        []string                    `json:"notes"`
	DurationMs   int64                       `json:"durationMs"`
}

type job struct {
	JobID      string         `json:"jobId"`
	Tool       string         `json:"tool"`
	Mode       string         `json:"mode"`
	Status     string         `json:"status"`
	Headline   string         `json:"headline"`
	CreatedAt  string         `json:"createdAt"`
	StartedAt  string         `json:"startedAt"`
	FinishedAt string         `json:"finishedAt"`
	DurationMs int64          `json:"durationMs"`
	Error      string         `json:"error"`
	Target     map[string]any `json:"target"`
	Options    map[string]any `json:"options"`
}

type jobResult struct {
	Job     job      `json:"job"`
	Summary *summary `json:"summary"`
}

type event struct {
	Seq     int    `json:"seq"`
	T       int    `json:"t"`
	Type    string `json:"type"`
	Message string `json:"message"`
	Status  string `json:"status"`
	Percent int    `json:"percent"`
}

func main() {
	os.Exit(run(os.Args[1:]))
}

var globalBoolFlags = map[string]bool{
	"json": true, "ndjson": true, "raw": true, "no-color": true, "detach": true,
}

var globalValueFlags = map[string]bool{
	"timeout": true, "runner-dir": true, "host": true, "port": true, "user": true, "identity": true,
}

// hoistGlobalFlags lets callers put flags such as --json after the command.
// Parsing stops at "--" so target program arguments are never rewritten.
func hoistGlobalFlags(args []string) []string {
	var leading, rest []string
	for i := 0; i < len(args); i++ {
		arg := args[i]
		if arg == "--" {
			rest = append(rest, args[i:]...)
			break
		}
		name := strings.TrimPrefix(arg, "--")
		if eq := strings.IndexByte(name, '='); eq >= 0 {
			name = name[:eq]
		}
		if strings.HasPrefix(arg, "--") && globalBoolFlags[name] {
			leading = append(leading, arg)
			continue
		}
		if strings.HasPrefix(arg, "--") && globalValueFlags[name] {
			leading = append(leading, arg)
			if !strings.Contains(arg, "=") && i+1 < len(args) {
				i++
				leading = append(leading, args[i])
			}
			continue
		}
		rest = append(rest, arg)
	}
	return append(leading, rest...)
}

func run(args []string) int {
	a := &app{timeout: 15 * time.Minute}
	root := flag.NewFlagSet("rk5b+_perf", flag.ContinueOnError)
	root.SetOutput(os.Stderr)
	a.remote.Flags(root)
	root.BoolVar(&a.json, "json", false, "输出 rkperf/v1 JSON（适合 AI 与脚本）")
	root.BoolVar(&a.ndjson, "ndjson", false, "事件以 NDJSON 输出，最后一行是结果")
	root.BoolVar(&a.raw, "raw", false, "显示板端原始证据路径与附件清单")
	root.BoolVar(&a.noColor, "no-color", false, "禁用 ANSI 颜色")
	root.BoolVar(&a.detach, "detach", false, "只启动任务，不等待结果")
	root.DurationVar(&a.timeout, "timeout", 15*time.Minute, "等待任务完成的最长时间")
	root.StringVar(&a.runner, "runner-dir", "", "板端 runner 目录（高级用法）")
	root.Usage = func() {
		fmt.Fprintln(os.Stderr, "用法: rk5b+_perf [连接参数] <命令> [参数]")
		fmt.Fprintln(os.Stderr, "命令: doctor ps tools schema guide strace ltrace perf tcpdump dmesg gdb jobs report events stop rm fetch")
		fmt.Fprintln(os.Stderr, "示例: rk5b+_perf strace --pid 1234 --duration 10")
		fmt.Fprintln(os.Stderr, "      rk5b+_perf perf record --pid 1234 --duration 15")
		fmt.Fprintln(os.Stderr, "      rk5b+_perf perf record -- ./spin")
		root.PrintDefaults()
	}
	if err := root.Parse(hoistGlobalFlags(args)); err != nil {
		return 2
	}
	if err := a.remote.Validate(); err != nil {
		fmt.Fprintln(os.Stderr, "连接参数错误:", err)
		return 2
	}
	rest := root.Args()
	if len(rest) == 0 {
		root.Usage()
		return 2
	}
	ctx := context.Background()
	var code int
	var err error
	switch rest[0] {
	case "doctor":
		code, err = a.cmdDoctor(ctx)
	case "ps":
		code, err = a.cmdPS(ctx)
	case "tools", "capabilities":
		code, err = a.cmdTools(ctx)
	case "schema":
		code, err = a.cmdSchema(ctx, rest[1:])
	case "guide":
		a.printGuide()
		return 0
	case "strace":
		code, err = a.cmdStrace(ctx, rest[1:])
	case "ltrace":
		code, err = a.cmdLtrace(ctx, rest[1:])
	case "perf":
		code, err = a.cmdPerf(ctx, rest[1:])
	case "tcpdump":
		code, err = a.cmdTcpdump(ctx, rest[1:])
	case "dmesg":
		code, err = a.cmdDmesg(ctx, rest[1:])
	case "gdb":
		code, err = a.cmdGdb(ctx, rest[1:])
	case "jobs", "list":
		code, err = a.cmdJobs(ctx, rest[1:])
	case "report":
		code, err = a.cmdReport(ctx, rest[1:])
	case "events":
		code, err = a.cmdEvents(ctx, rest[1:])
	case "stop":
		code, err = a.cmdStop(ctx, rest[1:])
	case "rm", "delete":
		code, err = a.cmdDelete(ctx, rest[1:])
	case "fetch":
		code, err = a.cmdFetch(ctx, rest[1:])
	default:
		fmt.Fprintln(os.Stderr, "未知命令:", rest[0])
		root.Usage()
		return 2
	}
	if err != nil {
		var re *rpcError
		if errors.As(err, &re) {
			fmt.Fprintln(os.Stderr, "错误:", re.Message)
			return exitCode(re.Code)
		}
		fmt.Fprintln(os.Stderr, "错误:", err)
		if code == 0 {
			code = 7
		}
	}
	return code
}

func exitCode(code string) int {
	switch code {
	case "invalid", "unknown_op":
		return 2
	case "not_found":
		return 3
	case "permission", "busy":
		return 4
	case "timeout":
		return 5
	case "unavailable":
		return 6
	default:
		return 7
	}
}

func (a *app) ensureRunner(ctx context.Context) (string, error) {
	if a.runner != "" {
		return a.runner, nil
	}
	archive, hash, err := runnerArchive()
	if err != nil {
		return "", err
	}
	dir := "$HOME/.local/lib/rkperf/" + hash
	check := fmt.Sprintf("mkdir -p %s && test -f %s/rkperf_runner.py", shellQuote(dir), shellQuote(dir))
	cctx, cancel := context.WithTimeout(ctx, 25*time.Second)
	defer cancel()
	cmd := a.remote.Command(cctx, check)
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	if err := cmd.Run(); err == nil {
		return dir, nil
	}
	unpack := fmt.Sprintf("mkdir -p %s && tar -xzf - -C %s", shellQuote(dir), shellQuote(dir))
	cctx2, cancel2 := context.WithTimeout(ctx, 45*time.Second)
	defer cancel2()
	cmd2 := a.remote.CommandInput(cctx2, unpack, bytes.NewReader(archive))
	cmd2.Stderr = &stderr
	if err := cmd2.Run(); err != nil {
		return "", fmt.Errorf("上传 board 端 runner 失败: %v (%s)", err, strings.TrimSpace(stderr.String()))
	}
	return dir, nil
}

// shellQuote keeps ~/$HOME expansion out of the remote path by quoting only
// the suffix; dir starts with the literal $HOME expression.
func shellQuote(s string) string {
	if strings.HasPrefix(s, "$HOME/") {
		rest := strings.TrimPrefix(s, "$HOME/")
		return "\"$HOME/" + strings.ReplaceAll(strings.ReplaceAll(rest, `\`, `\\`), `"`, `\"`) + "\""
	}
	return remote.Quote(s)
}

func runnerArchive() ([]byte, string, error) {
	names, err := fs.Glob(runnerFS, "runner/*.py")
	if err != nil || len(names) == 0 {
		return nil, "", errors.New("CLI 未内置 runner 文件")
	}
	sort.Strings(names)
	var buf bytes.Buffer
	gz := gzip.NewWriter(&buf)
	tw := tar.NewWriter(gz)
	for _, name := range names {
		data, err := runnerFS.ReadFile(name)
		if err != nil {
			return nil, "", err
		}
		header := &tar.Header{Name: filepath.Base(name), Mode: 0o755, Size: int64(len(data)), ModTime: time.Now()}
		if err := tw.WriteHeader(header); err != nil {
			return nil, "", err
		}
		if _, err := tw.Write(data); err != nil {
			return nil, "", err
		}
	}
	if err := tw.Close(); err != nil {
		return nil, "", err
	}
	if err := gz.Close(); err != nil {
		return nil, "", err
	}
	sum := sha256.Sum256(buf.Bytes())
	return buf.Bytes(), hex.EncodeToString(sum[:8]), nil
}

func (a *app) rpc(ctx context.Context, payload map[string]any) (json.RawMessage, error) {
	dir, err := a.ensureRunner(ctx)
	if err != nil {
		return nil, err
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	script := fmt.Sprintf("python3 %s/rkperf_runner.py rpc", shellQuote(dir))
	cctx, cancel := context.WithTimeout(ctx, 40*time.Second)
	defer cancel()
	cmd := a.remote.CommandInput(cctx, script, bytes.NewReader(body))
	var stdout, stderr bytes.Buffer
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr
	if err := cmd.Run(); err != nil {
		if cctx.Err() != nil {
			return nil, &rpcError{Code: "timeout", Message: "板端 RPC 超时"}
		}
		return nil, fmt.Errorf("板端执行器不可用: %v (%s)", err, strings.TrimSpace(stderr.String()))
	}
	var response rpcResponse
	if err := json.Unmarshal(stdout.Bytes(), &response); err != nil {
		return nil, fmt.Errorf("板端返回不是 JSON: %v (%s)", err, strings.TrimSpace(stdout.String()))
	}
	if !response.OK {
		return nil, &rpcError{Code: response.Code, Message: response.Error}
	}
	return response.Result, nil
}

func (a *app) startJob(ctx context.Context, request map[string]any) (*job, error) {
	raw, err := a.rpc(ctx, map[string]any{"op": "start", "request": request})
	if err != nil {
		return nil, err
	}
	var j job
	if err := json.Unmarshal(raw, &j); err != nil {
		return nil, err
	}
	return &j, nil
}

func (a *app) waitJob(ctx context.Context, jobID string, startOffset int) (*jobResult, error) {
	deadline := time.Now().Add(a.timeout)
	offset := startOffset
	for {
		if time.Now().After(deadline) {
			return nil, &rpcError{Code: "timeout", Message: fmt.Sprintf("等待超时；任务 %s 仍在板端运行，可用 report %s 查看", jobID, jobID)}
		}
		if raw, err := a.rpc(ctx, map[string]any{"op": "events", "jobId": jobID, "start": offset, "limit": 500}); err == nil {
			var result struct {
				Events []event `json:"events"`
				Next   *int    `json:"next"`
			}
			if json.Unmarshal(raw, &result) == nil {
				for _, ev := range result.Events {
					a.printEvent(ev)
				}
				if result.Next != nil {
					offset = *result.Next
				} else {
					offset += len(result.Events)
				}
			}
		}
		raw, err := a.rpc(ctx, map[string]any{"op": "status", "jobId": jobID})
		if err != nil {
			return nil, err
		}
		var res jobResult
		if err := json.Unmarshal(raw, &res); err != nil {
			return nil, err
		}
		switch res.Job.Status {
		case "queued", "running":
			time.Sleep(400 * time.Millisecond)
			continue
		default:
			return &res, nil
		}
	}
}

func (a *app) printEvent(ev event) {
	if a.ndjson {
		line, _ := json.Marshal(ev)
		fmt.Println(string(line))
		return
	}
	if ev.Message == "" {
		return
	}
	if a.json {
		return
	}
	if ev.Type == "status" && (ev.Status == "succeeded" || ev.Status == "failed" || ev.Status == "cancelled") {
		return
	}
	fmt.Fprintf(os.Stderr, "· %s\n", ev.Message)
}

func (a *app) runAndPrint(ctx context.Context, request map[string]any) (int, error) {
	j, err := a.startJob(ctx, request)
	if err != nil {
		return 0, err
	}
	if !a.json && !a.ndjson {
		fmt.Fprintf(os.Stderr, "任务 %s 已启动（%s / %s）\n", j.JobID, j.Tool, j.Mode)
	}
	if a.detach {
		if a.json {
			out, _ := json.MarshalIndent(j, "", "  ")
			fmt.Println(string(out))
		} else {
			fmt.Println(j.JobID)
		}
		return 0, nil
	}
	res, err := a.waitJob(ctx, j.JobID, 0)
	if err != nil {
		return 0, err
	}
	if res.Summary == nil {
		if res.Job.Status == "cancelled" {
			fmt.Fprintf(os.Stderr, "任务已停止: %s\n", res.Job.Headline)
			return 0, nil
		}
		return 0, fmt.Errorf("任务结束但没有结果: %s", res.Job.Error)
	}
	if a.json || a.ndjson {
		out, _ := json.Marshal(res.Summary)
		fmt.Println(string(out))
	} else {
		a.renderSummary(res.Summary)
	}
	if res.Job.Status == "cancelled" {
		return 0, nil
	}
	if res.Job.Status == "failed" {
		return 0, &rpcError{Code: "internal", Message: res.Job.Error}
	}
	return 0, nil
}

func (a *app) post(ctx context.Context, tool, mode string, pid int, command []string, options map[string]any) (int, error) {
	req := map[string]any{"tool": tool, "mode": mode, "options": options}
	if mode == "attach" {
		req["pid"] = pid
	}
	if mode == "launch" {
		req["command"] = command
	}
	return a.runAndPrint(ctx, req)
}

func (a *app) cmdDoctor(ctx context.Context) (int, error) {
	raw, err := a.rpc(ctx, map[string]any{"op": "doctor"})
	if err != nil {
		return 0, err
	}
	if a.json || a.ndjson {
		fmt.Println(string(raw))
		return 0, nil
	}
	var result struct {
		OK     bool           `json:"ok"`
		Host   map[string]any `json:"host"`
		Checks []struct {
			ID     string `json:"id"`
			Label  string `json:"label"`
			OK     bool   `json:"ok"`
			Detail string `json:"detail"`
		} `json:"checks"`
		RunnerVersion string `json:"runnerVersion"`
	}
	if err := json.Unmarshal(raw, &result); err != nil {
		return 0, err
	}
	fmt.Printf("rkperf runner %s · %s\n", result.RunnerVersion, valueString(result.Host["hostname"]))
	for _, check := range result.Checks {
		mark := paint("可用", "32", a.color())
		if !check.OK {
			mark = paint("不可用", "33", a.color())
		}
		fmt.Printf("  %-16s %s  %s\n", check.Label, mark, check.Detail)
	}
	if !result.OK {
		fmt.Println("\n基础工具不完整；大多数分析仍可用，但缺失项会给出中文原因。")
	}
	return 0, nil
}

func (a *app) cmdPS(ctx context.Context) (int, error) {
	raw, err := a.rpc(ctx, map[string]any{"op": "ps", "limit": 60})
	if err != nil {
		return 0, err
	}
	if a.json || a.ndjson {
		fmt.Println(string(raw))
		return 0, nil
	}
	var result struct {
		Processes []struct {
			PID     int    `json:"pid"`
			Name    string `json:"name"`
			Command string `json:"command"`
			Threads int    `json:"threads"`
			RSS     int64  `json:"rss"`
		} `json:"processes"`
	}
	if err := json.Unmarshal(raw, &result); err != nil {
		return 0, err
	}
	fmt.Printf("%8s  %-18s %8s %10s  %s\n", "PID", "进程", "线程", "内存", "命令")
	for _, p := range result.Processes {
		fmt.Printf("%8d  %-18.18s %8d %10s  %s\n", p.PID, p.Name, p.Threads, humanBytes(p.RSS), truncate(p.Command, 100))
	}
	return 0, nil
}

func (a *app) cmdTools(ctx context.Context) (int, error) {
	raw, err := a.rpc(ctx, map[string]any{"op": "tools"})
	if err != nil {
		return 0, err
	}
	if a.json || a.ndjson {
		fmt.Println(string(raw))
		return 0, nil
	}
	var result struct {
		Tools []struct {
			ID        string `json:"id"`
			Name      string `json:"name"`
			Available bool   `json:"available"`
			Version   string `json:"version"`
			Reason    string `json:"reason"`
		} `json:"tools"`
		NotSupported []struct {
			Label  string `json:"label"`
			Reason string `json:"reason"`
		} `json:"notSupported"`
	}
	if err := json.Unmarshal(raw, &result); err != nil {
		return 0, err
	}
	for _, tool := range result.Tools {
		state := paint("可用", "32", a.color())
		detail := tool.Version
		if !tool.Available {
			state = paint("不可用", "33", a.color())
			detail = tool.Reason
		}
		fmt.Printf("%-14s %s  %s\n", tool.Name, state, detail)
	}
	for _, item := range result.NotSupported {
		fmt.Printf("%-14s %s  %s\n", item.Label, paint("暂不支持", "33", a.color()), item.Reason)
	}
	return 0, nil
}

func (a *app) cmdSchema(ctx context.Context, args []string) (int, error) {
	if len(args) > 1 {
		return 2, errors.New("用法: rk5b+_perf schema [工具 ID]")
	}
	raw, err := a.rpc(ctx, map[string]any{"op": "schema"})
	if err != nil {
		return 0, err
	}
	if a.json || a.ndjson || len(args) == 1 {
		if len(args) == 0 || a.json || a.ndjson {
			fmt.Println(string(raw))
			return 0, nil
		}
		var result struct {
			Tools []map[string]any `json:"tools"`
		}
		if err := json.Unmarshal(raw, &result); err != nil {
			return 0, err
		}
		for _, tool := range result.Tools {
			if valueString(tool["id"]) == args[0] {
				out, _ := json.MarshalIndent(tool, "", "  ")
				fmt.Println(string(out))
				return 0, nil
			}
		}
		return 3, fmt.Errorf("未知工具: %s", args[0])
	}
	var result struct {
		Tools []struct {
			ID     string   `json:"id"`
			Name   string   `json:"name"`
			Modes  []string `json:"modes"`
			Why    string   `json:"why"`
			Fields []struct {
				Key     string `json:"key"`
				Label   string `json:"label"`
				Help    string `json:"help"`
				Type    string `json:"type"`
				Default any    `json:"default"`
			} `json:"fields"`
		} `json:"tools"`
	}
	if err := json.Unmarshal(raw, &result); err != nil {
		return 0, err
	}
	for _, tool := range result.Tools {
		fmt.Printf("\n%s  (%s)\n", tool.Name, tool.ID)
		fmt.Printf("  %s\n", tool.Why)
		for _, f := range tool.Fields {
			fmt.Printf("  --%-14s %-22s 默认 %-10s %s\n", f.Key, f.Label, valueString(f.Default), f.Help)
		}
	}
	return 0, nil
}

func (a *app) cmdStrace(ctx context.Context, args []string) (int, error) {
	fs := flag.NewFlagSet("strace", flag.ContinueOnError)
	pid := fs.Int("pid", 0, "附加到已有进程 PID")
	duration := fs.Int("duration", 10, "采样秒数")
	syscalls := fs.String("syscalls", "all", "all/network/file/process/memory/ipc/signal")
	follow := fs.Bool("follow-forks", true, "跟随子进程")
	stringLen := fs.Int("string-len", 256, "参数字符串长度")
	slow := fs.Int("slow-ms", 20, "慢调用阈值毫秒")
	if err := fs.Parse(args); err != nil {
		return 2, err
	}
	mode, command, err := target(fs.Args(), *pid)
	if err != nil {
		return 2, err
	}
	return a.post(ctx, "strace", mode, *pid, command, map[string]any{"syscalls": *syscalls, "duration": *duration, "followForks": *follow, "stringLen": *stringLen, "slowMs": *slow})
}

func (a *app) cmdLtrace(ctx context.Context, args []string) (int, error) {
	fs := flag.NewFlagSet("ltrace", flag.ContinueOnError)
	pid := fs.Int("pid", 0, "附加到已有进程 PID")
	duration := fs.Int("duration", 10, "采样秒数")
	library := fs.String("library", "", "只追踪指定动态库")
	follow := fs.Bool("follow-forks", true, "跟随子进程")
	stringLen := fs.Int("string-len", 256, "参数字符串长度")
	slow := fs.Int("slow-ms", 10, "慢调用阈值毫秒")
	if err := fs.Parse(args); err != nil {
		return 2, err
	}
	mode, command, err := target(fs.Args(), *pid)
	if err != nil {
		return 2, err
	}
	return a.post(ctx, "ltrace", mode, *pid, command, map[string]any{"library": *library, "duration": *duration, "followForks": *follow, "stringLen": *stringLen, "slowMs": *slow})
}

func (a *app) cmdPerf(ctx context.Context, args []string) (int, error) {
	if len(args) == 0 {
		return 2, errors.New("用法: rk5b+_perf perf stat|record|report")
	}
	switch args[0] {
	case "stat":
		fs := flag.NewFlagSet("perf stat", flag.ContinueOnError)
		pid := fs.Int("pid", 0, "附加到已有进程 PID")
		duration := fs.Int("duration", 10, "采样秒数")
		events := fs.String("events", "basic", "basic 或 sched")
		interval := fs.Int("interval", 0, "刷新间隔秒数（0=只在结束输出）")
		if err := fs.Parse(args[1:]); err != nil {
			return 2, err
		}
		mode, command, err := target(fs.Args(), *pid)
		if err != nil {
			return 2, err
		}
		return a.post(ctx, "perf-stat", mode, *pid, command, map[string]any{"events": *events, "duration": *duration, "interval": *interval})
	case "record":
		fs := flag.NewFlagSet("perf record", flag.ContinueOnError)
		pid := fs.Int("pid", 0, "附加到已有进程 PID")
		duration := fs.Int("duration", 10, "采样秒数")
		event := fs.String("event", "cycles", "cycles/instructions/branch-misses")
		frequency := fs.Int("frequency", 99, "采样频率 Hz")
		callGraph := fs.Bool("call-graph", true, "采集调用栈")
		top := fs.Int("top", 20, "展示热点数量")
		if err := fs.Parse(args[1:]); err != nil {
			return 2, err
		}
		mode, command, err := target(fs.Args(), *pid)
		if err != nil {
			return 2, err
		}
		return a.post(ctx, "perf-record", mode, *pid, command, map[string]any{"event": *event, "duration": *duration, "frequency": *frequency, "callGraph": *callGraph, "topN": *top})
	case "report":
		return a.cmdReport(ctx, args[1:])
	default:
		return 2, errors.New("perf 子命令必须是 stat、record 或 report")
	}
}

func (a *app) cmdTcpdump(ctx context.Context, args []string) (int, error) {
	fs := flag.NewFlagSet("tcpdump", flag.ContinueOnError)
	iface := fs.String("interface", "any", "网卡名称")
	filter := fs.String("filter", "", "BPF 过滤器，例如 tcp port 443")
	duration := fs.Int("duration", 10, "抓包秒数")
	packets := fs.Int("packets", 2000, "最多报文数")
	snaplen := fs.Int("snaplen", 128, "每包抓取字节数")
	if err := fs.Parse(args); err != nil {
		return 2, err
	}
	if fs.NArg() != 0 {
		return 2, errors.New("tcpdump 不接受位置参数；请用 --filter")
	}
	return a.post(ctx, "tcpdump", "capture", 0, nil, map[string]any{"interface": *iface, "filter": *filter, "duration": *duration, "packetCount": *packets, "snaplen": *snaplen})
}

func (a *app) cmdDmesg(ctx context.Context, args []string) (int, error) {
	fs := flag.NewFlagSet("dmesg", flag.ContinueOnError)
	lines := fs.Int("lines", 200, "读取行数")
	level := fs.String("level", "all", "all/warn/err")
	grep := fs.String("grep", "", "关键词")
	if err := fs.Parse(args); err != nil {
		return 2, err
	}
	if fs.NArg() != 0 {
		return 2, errors.New("dmesg 不接受位置参数")
	}
	return a.post(ctx, "dmesg", "snapshot", 0, nil, map[string]any{"lines": *lines, "level": *level, "grep": *grep})
}

func (a *app) cmdGdb(ctx context.Context, args []string) (int, error) {
	fs := flag.NewFlagSet("gdb", flag.ContinueOnError)
	pid := fs.Int("pid", 0, "附加到已有进程 PID")
	duration := fs.Int("duration", 10, "诊断秒数")
	threads := fs.String("threads", "all", "all/current")
	depth := fs.Int("depth", 20, "每个线程栈深度")
	registers := fs.Bool("registers", true, "包含寄存器快照")
	if err := fs.Parse(args); err != nil {
		return 2, err
	}
	mode, command, err := target(fs.Args(), *pid)
	if err != nil {
		return 2, err
	}
	return a.post(ctx, "gdb", mode, *pid, command, map[string]any{"duration": *duration, "threads": *threads, "depth": *depth, "registers": *registers})
}

func target(args []string, pid int) (string, []string, error) {
	if pid > 0 && len(args) > 0 {
		return "", nil, errors.New("--pid 与启动命令只能二选一")
	}
	if pid > 0 {
		return "attach", nil, nil
	}
	if len(args) == 0 {
		return "", nil, errors.New("请用 --pid 指定进程，或在 -- 后给出启动命令")
	}
	return "launch", args, nil
}

func (a *app) cmdJobs(ctx context.Context, args []string) (int, error) {
	fs := flag.NewFlagSet("jobs", flag.ContinueOnError)
	limit := fs.Int("limit", 30, "条数")
	if err := fs.Parse(args); err != nil {
		return 2, err
	}
	raw, err := a.rpc(ctx, map[string]any{"op": "list", "limit": *limit})
	if err != nil {
		return 0, err
	}
	if a.json || a.ndjson {
		fmt.Println(string(raw))
		return 0, nil
	}
	var result struct {
		Jobs []job `json:"jobs"`
	}
	if err := json.Unmarshal(raw, &result); err != nil {
		return 0, err
	}
	fmt.Printf("%-20s  %-12s %-8s %-10s %8s  %s\n", "任务", "工具", "模式", "状态", "耗时", "摘要")
	for _, j := range result.Jobs {
		fmt.Printf("%-20s  %-12s %-8s %-10s %8s  %s\n", j.JobID, j.Tool, j.Mode, j.Status, fmtDuration(j.DurationMs), truncate(j.Headline, 60))
	}
	return 0, nil
}

func (a *app) cmdReport(ctx context.Context, args []string) (int, error) {
	fs := flag.NewFlagSet("report", flag.ContinueOnError)
	if err := fs.Parse(args); err != nil {
		return 2, err
	}
	if fs.NArg() != 1 {
		return 2, errors.New("用法: rk5b+_perf report <job-id>")
	}
	raw, err := a.rpc(ctx, map[string]any{"op": "get", "jobId": fs.Arg(0)})
	if err != nil {
		return 0, err
	}
	var res jobResult
	if err := json.Unmarshal(raw, &res); err != nil {
		return 0, err
	}
	if a.json || a.ndjson {
		if res.Summary != nil {
			out, _ := json.Marshal(res.Summary)
			fmt.Println(string(out))
		} else {
			fmt.Println(string(raw))
		}
		return 0, nil
	}
	if res.Summary == nil {
		fmt.Printf("任务 %s 状态 %s：%s\n", res.Job.JobID, res.Job.Status, res.Job.Headline)
		return 0, nil
	}
	a.renderSummary(res.Summary)
	return 0, nil
}

func (a *app) cmdEvents(ctx context.Context, args []string) (int, error) {
	fs := flag.NewFlagSet("events", flag.ContinueOnError)
	start := fs.Int("start", 0, "起始序号")
	limit := fs.Int("limit", 200, "条数")
	if err := fs.Parse(args); err != nil {
		return 2, err
	}
	if fs.NArg() != 1 {
		return 2, errors.New("用法: rk5b+_perf events <job-id>")
	}
	raw, err := a.rpc(ctx, map[string]any{"op": "events", "jobId": fs.Arg(0), "start": *start, "limit": *limit})
	if err != nil {
		return 0, err
	}
	var result struct {
		Events []event `json:"events"`
		Total  int     `json:"total"`
		Next   *int    `json:"next"`
	}
	if err := json.Unmarshal(raw, &result); err != nil {
		return 0, err
	}
	if a.json || a.ndjson {
		for _, ev := range result.Events {
			line, _ := json.Marshal(ev)
			fmt.Println(string(line))
		}
		return 0, nil
	}
	for _, ev := range result.Events {
		fmt.Printf("%4d  %-9s %s\n", ev.Seq, ev.Type, ev.Message)
	}
	if result.Next != nil {
		fmt.Printf("（共 %d 条，下一条从 %d 开始）\n", result.Total, *result.Next)
	}
	return 0, nil
}

func (a *app) cmdStop(ctx context.Context, args []string) (int, error) {
	if len(args) != 1 {
		return 2, errors.New("用法: rk5b+_perf stop <job-id>")
	}
	raw, err := a.rpc(ctx, map[string]any{"op": "stop", "jobId": args[0]})
	if err != nil {
		return 0, err
	}
	if a.json {
		fmt.Println(string(raw))
	} else {
		fmt.Println("已请求停止", args[0])
	}
	return 0, nil
}

func (a *app) cmdDelete(ctx context.Context, args []string) (int, error) {
	if len(args) != 1 {
		return 2, errors.New("用法: rk5b+_perf rm <job-id>")
	}
	raw, err := a.rpc(ctx, map[string]any{"op": "delete", "jobId": args[0]})
	if err != nil {
		return 0, err
	}
	if a.json {
		fmt.Println(string(raw))
	} else {
		fmt.Println("已删除", args[0])
	}
	return 0, nil
}

func (a *app) cmdFetch(ctx context.Context, args []string) (int, error) {
	fs := flag.NewFlagSet("fetch", flag.ContinueOnError)
	out := fs.String("out", "", "本地输出路径")
	if err := fs.Parse(args); err != nil {
		return 2, err
	}
	if fs.NArg() != 2 {
		return 2, errors.New("用法: rk5b+_perf fetch [--out 路径] <job-id> <artifact>")
	}
	jobID, name := fs.Arg(0), fs.Arg(1)
	path := *out
	if path == "" {
		path = filepath.Base(name)
	}
	handle, err := os.Create(path)
	if err != nil {
		return 0, err
	}
	defer handle.Close()
	offset := 0
	for {
		raw, err := a.rpc(ctx, map[string]any{"op": "artifact", "jobId": jobID, "name": name, "offset": offset, "limit": 1 << 20})
		if err != nil {
			return 0, err
		}
		var chunk struct {
			Base64 string `json:"base64"`
			Next   *int   `json:"next"`
			Size   int64  `json:"size"`
		}
		if err := json.Unmarshal(raw, &chunk); err != nil {
			return 0, err
		}
		data, err := base64.StdEncoding.DecodeString(chunk.Base64)
		if err != nil {
			return 0, err
		}
		if _, err := handle.Write(data); err != nil {
			return 0, err
		}
		if chunk.Next == nil {
			fmt.Printf("已保存 %s（%s）\n", path, humanBytes(chunk.Size))
			return 0, nil
		}
		offset = *chunk.Next
	}
}

func (a *app) printGuide() {
	fmt.Println(`rk5b+_perf · 面向 AI 的板端性能分析

常用流程
  rk5b+_perf doctor                         检查板端工具与权限
  rk5b+_perf ps                             列出当前用户进程
  rk5b+_perf strace --pid 1234              附加并追踪系统调用
  rk5b+_perf ltrace --pid 1234              附加并追踪库函数
  rk5b+_perf perf stat --pid 1234           看 CPU 时间、IPC、上下文切换
  rk5b+_perf perf record --pid 1234         采样热点并生成火焰图数据
  rk5b+_perf perf record -- ./spin          启动并跟随新进程
  rk5b+_perf tcpdump --interface any --filter "tcp port 443"
  rk5b+_perf dmesg --level warn             聚合内核异常
  rk5b+_perf gdb --pid 1234                 抓线程与调用栈
  rk5b+_perf jobs                           列出最近任务
  rk5b+_perf report <job-id>                以人类可读格式重放结果

给 AI 的建议
  --json    读取 rkperf/v1 结构，不要把中文摘要再解析成结构化字段
  --ndjson  读取进度事件；最后一行是结果
  --raw     查看原始证据路径；随后用 fetch 下载 pcap/perf.data
  --detach  只启动任务；之后用 jobs/report/events 查询

退出码
  0 完成  2 参数  3 目标  4 权限/忙  5 超时  6 工具不可用  7 内部`)
}

func (a *app) renderSummary(s *summary) {
	fmt.Printf("\n%s\n", paint(s.Headline, "1;36", a.color()))
	fmt.Printf("任务 %s · %s · %s", s.JobID, s.ToolName, s.Status)
	if s.DurationMs > 0 {
		fmt.Printf(" · %s", fmtDuration(s.DurationMs))
	}
	fmt.Println()
	if s.Target != nil {
		parts := make([]string, 0, 3)
		if v := valueString(s.Target["pid"]); v != "" {
			parts = append(parts, "PID "+v)
		}
		if v := valueString(s.Target["name"]); v != "" {
			parts = append(parts, v)
		}
		if v := valueString(s.Target["command"]); v != "" {
			parts = append(parts, "命令 "+v)
		}
		if len(parts) > 0 {
			fmt.Printf("目标: %s\n", strings.Join(parts, " · "))
		}
	}
	if len(s.Metrics) > 0 {
		fmt.Println("\n指标")
		for _, m := range s.Metrics {
			unit := m.Unit
			if unit != "" {
				unit = " " + unit
			}
			fmt.Printf("  %-16s %v%s\n", m.Label, m.Value, unit)
		}
	}
	if len(s.Findings) > 0 {
		fmt.Println("\n发现")
		for _, f := range s.Findings {
			fmt.Printf("  [%s] %s\n", severityLabel(f.Severity), f.Title)
			if f.Detail != "" {
				fmt.Printf("      %s\n", f.Detail)
			}
			for _, line := range f.Evidence {
				fmt.Printf("      · %s\n", truncate(line, 220))
			}
			if f.Suggestion != "" {
				fmt.Printf("      建议: %s\n", f.Suggestion)
			}
		}
	}
	renderTables(s.Tables, a.color())
	if len(s.Artifacts) > 0 {
		fmt.Println("\n原始证据")
		for _, item := range s.Artifacts {
			if item.Label != "" {
				fmt.Printf("  %-24s %10s  %s\n", item.Name, humanBytes(item.Size), item.Label)
			} else {
				fmt.Printf("  %-24s %10s\n", item.Name, humanBytes(item.Size))
			}
		}
		if a.raw {
			fmt.Printf("  板端路径: ~/.local/state/rkperf/jobs/%s/\n", s.JobID)
		}
	}
	if len(s.Notes) > 0 {
		fmt.Println("\n说明")
		for _, note := range s.Notes {
			fmt.Printf("  · %s\n", note)
		}
	}
	if len(s.NextCommands) > 0 {
		fmt.Println("\n下一步")
		for _, command := range s.NextCommands {
			fmt.Printf("  %s\n", command)
		}
	}
}

func renderTables(tables map[string][]map[string]any, color bool) {
	if len(tables) == 0 {
		return
	}
	order := []string{"topSyscalls", "topFunctions", "topSymbols", "conversations", "threads", "categories"}
	for _, key := range order {
		rows := tables[key]
		if len(rows) == 0 {
			continue
		}
		fmt.Printf("\n%s\n", tableTitle(key))
		for _, row := range rows {
			switch key {
			case "topSyscalls", "topFunctions":
				fmt.Printf("  %-28s %8s 次  最慢 %8s ms\n", truncate(valueString(row["name"]), 28), valueString(row["count"]), valueString(row["maxMs"]))
			case "topSymbols":
				fmt.Printf("  %7s%%  %-34s %s\n", valueString(row["overhead"]), truncate(valueString(row["symbol"]), 34), truncate(valueString(row["dso"]), 50))
			case "conversations":
				fmt.Printf("  %-58s %6s 包 %10s  RST %s\n", truncate(valueString(row["conversation"]), 58), valueString(row["packets"]), humanBytes(int64(number(row["bytes"]))), valueString(row["resets"]))
			case "threads":
				fmt.Printf("  #%-3s %-16s LWP %-8s %-24s %s 层\n", valueString(row["id"]), truncate(valueString(row["name"]), 16), valueString(row["lwp"]), truncate(valueString(row["top"]), 24), valueString(row["frames"]))
			case "categories":
				fmt.Printf("  %-18s %s 条\n", valueString(row["category"]), valueString(row["count"]))
			}
		}
	}
}

func tableTitle(key string) string {
	switch key {
	case "topSyscalls":
		return "系统调用排行"
	case "topFunctions":
		return "库函数排行"
	case "topSymbols":
		return "热点符号"
	case "conversations":
		return "网络会话"
	case "threads":
		return "线程现场"
	case "categories":
		return "内核日志分类"
	default:
		return key
	}
}

func severityLabel(severity string) string {
	switch severity {
	case "critical":
		return "严重"
	case "high":
		return "高"
	case "warning":
		return "警告"
	case "info":
		return "提示"
	case "good":
		return "正常"
	default:
		return severity
	}
}

func (a *app) color() bool {
	if a.noColor || os.Getenv("NO_COLOR") != "" {
		return false
	}
	info, err := os.Stdout.Stat()
	return err == nil && info.Mode()&os.ModeCharDevice != 0
}

func paint(text, code string, enabled bool) string {
	if !enabled {
		return text
	}
	return "\x1b[" + code + "m" + text + "\x1b[0m"
}

func valueString(value any) string {
	switch v := value.(type) {
	case nil:
		return ""
	case string:
		return v
	case float64:
		if v == float64(int64(v)) {
			return strconv.FormatInt(int64(v), 10)
		}
		return strconv.FormatFloat(v, 'f', 2, 64)
	case float32:
		return strconv.FormatFloat(float64(v), 'f', 2, 32)
	case int:
		return strconv.Itoa(v)
	case int64:
		return strconv.FormatInt(v, 10)
	case bool:
		if v {
			return "是"
		}
		return "否"
	default:
		data, _ := json.Marshal(v)
		return string(data)
	}
}

func number(value any) float64 {
	switch v := value.(type) {
	case float64:
		return v
	case int:
		return float64(v)
	case int64:
		return float64(v)
	case json.Number:
		f, _ := v.Float64()
		return f
	default:
		return 0
	}
}

func humanBytes(value int64) string {
	if value < 0 {
		return "不可用"
	}
	units := []string{"B", "KiB", "MiB", "GiB"}
	f := float64(value)
	i := 0
	for f >= 1024 && i < len(units)-1 {
		f /= 1024
		i++
	}
	if i == 0 {
		return fmt.Sprintf("%d %s", value, units[i])
	}
	return fmt.Sprintf("%.1f %s", f, units[i])
}

func fmtDuration(ms int64) string {
	if ms < 1000 {
		return fmt.Sprintf("%d ms", ms)
	}
	if ms < 60_000 {
		return fmt.Sprintf("%.1f s", float64(ms)/1000)
	}
	return fmt.Sprintf("%dm%02ds", ms/60_000, (ms%60_000)/1000)
}

func truncate(text string, limit int) string {
	text = strings.ReplaceAll(text, "\n", " ")
	runes := []rune(text)
	if len(runes) <= limit {
		return text
	}
	return string(runes[:limit-1]) + "…"
}
