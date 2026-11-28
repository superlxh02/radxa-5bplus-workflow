package main

import (
	"context"
	"errors"
	"fmt"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"
	_ "time/tzdata"

	"rockpanel/internal/collect"
	"rockpanel/internal/files"
	"rockpanel/internal/manage"
	"rockpanel/internal/perf"
	"rockpanel/internal/server"
	"rockpanel/web"
)

func env(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}
func main() {
	if e := run(); e != nil {
		log.Fatal(e)
	}
}
func run() error {
	mode := "web"
	if len(os.Args) > 1 {
		mode = os.Args[1]
	}
	socket := env("PANEL_SOCKET", "/run/rock-panel/agent.sock")
	if mode == "health" {
		target := "http://127.0.0.1:12345/healthz"
		client := &http.Client{Timeout: 3 * time.Second}
		if len(os.Args) > 2 && os.Args[2] == "agent" {
			target = "http://unix/healthz"
			client.Transport = &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
				return (&net.Dialer{}).DialContext(ctx, "unix", socket)
			}}
		}
		res, e := client.Get(target)
		if e != nil {
			return e
		}
		res.Body.Close()
		if res.StatusCode != 200 {
			return fmt.Errorf("health status %d", res.StatusCode)
		}
		return nil
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	var handler http.Handler
	var listener net.Listener
	var e error
	srv := &http.Server{ReadHeaderTimeout: 5 * time.Second, IdleTimeout: 90 * time.Second, MaxHeaderBytes: 64 << 10}
	switch mode {
	case "agent":
		if e = os.MkdirAll(env("PANEL_IPC_DIR", "/run/rock-panel"), 0770); e != nil {
			return e
		}
		if st, err := os.Lstat(socket); err == nil {
			if st.Mode()&os.ModeSocket == 0 {
				return errors.New("refusing to replace non-socket IPC path")
			}
			_ = os.Remove(socket)
		}
		listener, e = net.Listen("unix", socket)
		if e != nil {
			return e
		}
		defer os.Remove(socket)
		gid, _ := strconv.Atoi(env("PANEL_IPC_GID", "10000"))
		if e = os.Chown(socket, -1, gid); e != nil {
			return e
		}
		if e = os.Chmod(socket, 0660); e != nil {
			return e
		}
		mux := http.NewServeMux()
		mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
			server.WriteJSON(w, 200, map[string]string{"status": "ok", "version": server.Version})
		})
		collector := collect.New(collect.Config{ProcRoot: env("PANEL_PROC", "/host/proc"), SysRoot: env("PANEL_SYS", "/host/sys"), RootMount: env("PANEL_ROOT", "/host/root"), DataMount: env("PANEL_DATA", "/host/data")})
		collector.Start(ctx)
		collector.Register(mux)
		fileService := files.New(files.Config{Host: env("PANEL_SSH_HOST", "127.0.0.1:22"), User: env("PANEL_SSH_USER", "dev-lxh"), KeyFile: env("PANEL_SFTP_KEY", "/run/secrets/sftp_key"), KnownHostsFile: env("PANEL_KNOWN_HOSTS", "/run/secrets/known_hosts")})
		defer fileService.Close()
		fileService.Register(mux)
		manager := manage.New(manage.Config{DockerSocket: env("PANEL_DOCKER_SOCKET", "/var/run/docker.sock"), SSHHost: env("PANEL_SSH_HOST", "127.0.0.1:22"), SSHUser: env("PANEL_SSH_USER", "dev-lxh"), SSHKey: env("PANEL_CONTROL_KEY", "/run/secrets/control_key"), KnownHosts: env("PANEL_KNOWN_HOSTS", "/run/secrets/known_hosts")})
		manager.Register(mux)
		perfService := perf.New(perf.Config{SSHHost: env("PANEL_SSH_HOST", "127.0.0.1:22"), SSHUser: env("PANEL_SSH_USER", "dev-lxh"), SSHKey: env("PANEL_PERF_KEY", "/run/secrets/perf_key"), KnownHosts: env("PANEL_PERF_KNOWN_HOSTS", "/run/secrets/perf_known_hosts"), Runner: env("PANEL_PERF_RUNNER", "rkperf-runner rpc")})
		perfService.Register(mux)
		uid, _ := strconv.Atoi(env("PANEL_PEER_UID", "10001"))
		handler = server.RequirePeer(uint32(uid), mux)
		srv.ConnContext = server.PeerContext
	case "web":
		handler, e = server.New(server.Config{Socket: socket, UsersFile: env("PANEL_USERS_FILE", "/run/secrets/users"), Assets: web.Assets()})
		if e != nil {
			return e
		}
		listener, e = net.Listen("tcp", env("PANEL_LISTEN", ":12345"))
		if e != nil {
			return e
		}
	default:
		return fmt.Errorf("unknown role %s", mode)
	}
	srv.Handler = handler
	defer listener.Close()
	go func() {
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = srv.Shutdown(shutdown)
	}()
	log.Printf("rock-panel %s role=%s ready", server.Version, mode)
	if mode == "web" && os.Getenv("PANEL_TLS_CERT") != "" {
		e = srv.ServeTLS(listener, os.Getenv("PANEL_TLS_CERT"), os.Getenv("PANEL_TLS_KEY"))
	} else {
		e = srv.Serve(listener)
	}
	if errors.Is(e, http.ErrServerClosed) {
		return nil
	}
	return e
}
