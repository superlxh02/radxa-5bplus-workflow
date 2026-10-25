// rk_rate measures application throughput over the same encrypted SSH connection used for development.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math"
	"os"
	"os/signal"
	"radxa-tools/internal/remote"
	"time"
)

type result struct {
	Direction string  `json:"direction"`
	Bytes     int64   `json:"bytes"`
	Seconds   float64 `json:"seconds"`
	Mbps      float64 `json:"mbps"`
	MiBs      float64 `json:"mib_per_second"`
}

const sender = `import os,sys,time
duration=float(sys.argv[1])
out=sys.stdout.buffer
out.write(b'READY\n'); out.flush()
block=bytes(262144)
end=time.monotonic()+duration
try:
 while time.monotonic()<end:
  out.write(block)
 out.flush()
except BrokenPipeError:
 sys.exit(1)
`

const receiver = `import sys,time,json
print('READY',flush=True)
start=time.monotonic(); total=0
while True:
 block=sys.stdin.buffer.read(262144)
 if not block: break
 total+=len(block)
print(json.dumps({'bytes':total,'seconds':time.monotonic()-start}),flush=True)
`

func measure(ctx context.Context, c remote.Config, direction string, duration time.Duration) (result, error) {
	ctx, cancel := context.WithTimeout(ctx, duration+60*time.Second)
	defer cancel()
	script := receiver
	if direction == "download" {
		script = sender
	}
	cmd := c.Command(ctx, "python3 -u -c "+remote.Quote(script)+" "+remote.Quote(fmt.Sprint(duration.Seconds())))
	cmd.Stderr = os.Stderr
	out, err := cmd.StdoutPipe()
	if err != nil {
		return result{}, err
	}
	in, err := cmd.StdinPipe()
	if err != nil {
		return result{}, err
	}
	if err = cmd.Start(); err != nil {
		return result{}, err
	}
	r := bufio.NewReaderSize(out, 262144)
	line, err := r.ReadString('\n')
	if err != nil || line != "READY\n" {
		_ = in.Close()
		cancel()
		_ = cmd.Wait()
		return result{}, fmt.Errorf("远端未就绪，请检查 SSH 认证及 Python 3: %v", err)
	}
	start := time.Now()
	var n int64
	var seconds float64
	if direction == "download" {
		_ = in.Close()
		n, err = io.Copy(io.Discard, r)
		seconds = time.Since(start).Seconds()
	} else {
		block := make([]byte, 262144)
		deadline := start.Add(duration)
		for time.Now().Before(deadline) && ctx.Err() == nil {
			var written int
			written, err = in.Write(block)
			n += int64(written)
			if err != nil {
				break
			}
		}
		_ = in.Close()
		var report struct {
			Bytes   int64
			Seconds float64
		}
		if err == nil {
			err = json.NewDecoder(r).Decode(&report)
		}
		if err == nil && report.Bytes != n {
			err = fmt.Errorf("收发字节数不一致: %d != %d", n, report.Bytes)
		}
		seconds = report.Seconds
	}
	waitErr := cmd.Wait()
	if err != nil {
		return result{}, err
	}
	if waitErr != nil {
		return result{}, waitErr
	}
	if n == 0 || seconds <= 0 {
		return result{}, fmt.Errorf("没有有效测速数据")
	}
	return result{direction, n, seconds, float64(n) * 8 / seconds / 1e6, float64(n) / seconds / 1048576}, nil
}

func run(ctx context.Context) error {
	var c remote.Config
	c.Flags(flag.CommandLine)
	seconds := flag.Float64("duration", 5, "每个方向的测速秒数（1..3600）")
	direction := flag.String("direction", "both", "both / upload / download")
	jsonOutput := flag.Bool("json", false, "输出 JSON 结果")
	flag.Parse()
	if flag.NArg() != 0 {
		return fmt.Errorf("不接受位置参数；使用 --help 查看用法")
	}
	if err := c.Validate(); err != nil {
		return err
	}
	if math.IsNaN(*seconds) || math.IsInf(*seconds, 0) || *seconds < 1 || *seconds > 3600 {
		return fmt.Errorf("duration 必须为 1..3600 秒")
	}
	directions := []string{*direction}
	if *direction == "both" {
		directions = []string{"upload", "download"}
	} else if *direction != "upload" && *direction != "download" {
		return fmt.Errorf("direction 必须为 both、upload 或 download")
	}
	results := make([]result, 0, len(directions))
	for _, d := range directions {
		fmt.Fprintf(os.Stderr, "正在测速 %s → %s:%d，每方向 %.1f 秒……\n", d, c.Host, c.Port, *seconds)
		r, err := measure(ctx, c, d, time.Duration(*seconds*float64(time.Second)))
		if err != nil {
			return err
		}
		results = append(results, r)
		if !*jsonOutput {
			label := "上传 Mac → 开发板"
			if d == "download" {
				label = "下载 开发板 → Mac"
			}
			fmt.Printf("%s：%.2f Mbps | %.2f MiB/s | %.2f 秒 | %.2f MiB\n", label, r.Mbps, r.MiBs, r.Seconds, float64(r.Bytes)/1048576)
		}
	}
	if *jsonOutput {
		return json.NewEncoder(os.Stdout).Encode(results)
	}
	fmt.Println("这是 SSH 加密通道实际吞吐量，包含 SSH/CPU 开销，不等于网卡标称速率。")
	return nil
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	if err := run(ctx); err != nil {
		if errors.Is(err, context.Canceled) {
			fmt.Fprintln(os.Stderr, "测速已取消")
		} else {
			fmt.Fprintln(os.Stderr, "测速失败：", err)
		}
		os.Exit(1)
	}
}
