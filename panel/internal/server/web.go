package server

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"mime"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"path"
	"runtime"
	"strings"
	"sync"
	"time"
)

const Version = "0.2.0"

type Config struct {
	Socket, PasswordFile string
	Assets               fs.FS
}
type session struct {
	csrf    string
	expires time.Time
}
type attempts struct {
	count int
	until time.Time
}
type Web struct {
	cfg      Config
	password [32]byte
	mu       sync.Mutex
	sessions map[string]session
	attempts map[string]attempts
	proxy    *httputil.ReverseProxy
}

func New(cfg Config) (http.Handler, error) {
	password, err := os.ReadFile(cfg.PasswordFile)
	if err != nil {
		return nil, errors.New("cannot read panel password secret")
	}
	password = []byte(strings.TrimSpace(string(password)))
	if len(password) < 12 {
		return nil, errors.New("panel password must have at least 12 characters")
	}
	w := &Web{cfg: cfg, password: sha256.Sum256(password), sessions: make(map[string]session), attempts: make(map[string]attempts)}
	target, _ := url.Parse("http://agent")
	w.proxy = httputil.NewSingleHostReverseProxy(target)
	w.proxy.Transport = &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
		return (&net.Dialer{Timeout: 5 * time.Second}).DialContext(ctx, "unix", cfg.Socket)
	}, MaxIdleConns: 16, MaxIdleConnsPerHost: 16, IdleConnTimeout: 90 * time.Second, ResponseHeaderTimeout: 10 * time.Minute}
	w.proxy.FlushInterval = -1
	w.proxy.ErrorHandler = func(rw http.ResponseWriter, r *http.Request, e error) {
		JSONError(rw, http.StatusBadGateway, "操作端暂时不可用，请稍后重试")
	}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(rw http.ResponseWriter, r *http.Request) {
		WriteJSON(rw, 200, map[string]any{"status": "ok", "version": Version, "goVersion": runtime.Version()})
	})
	mux.HandleFunc("GET /api/v1/session", w.session)
	mux.HandleFunc("POST /api/v1/login", w.login)
	mux.HandleFunc("POST /api/v1/logout", w.logout)
	mux.HandleFunc("/api/v1/", w.agent)
	mux.HandleFunc("/", w.static)
	return w.headers(mux), nil
}

func WriteJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}
func JSONError(w http.ResponseWriter, status int, message string) {
	WriteJSON(w, status, map[string]string{"error": message})
}
func randomToken() string {
	var b [32]byte
	if _, e := rand.Read(b[:]); e != nil {
		panic(e)
	}
	return hex.EncodeToString(b[:])
}
func (w *Web) lookup(r *http.Request) (string, session, bool) {
	c, e := r.Cookie("rock_panel_session")
	if e != nil {
		return "", session{}, false
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	s, ok := w.sessions[c.Value]
	if !ok || time.Now().After(s.expires) {
		delete(w.sessions, c.Value)
		return "", session{}, false
	}
	return c.Value, s, true
}
func (w *Web) session(rw http.ResponseWriter, r *http.Request) {
	_, s, ok := w.lookup(r)
	out := map[string]any{"authenticated": ok, "version": Version}
	if ok {
		out["csrf"] = s.csrf
	}
	WriteJSON(rw, 200, out)
}
func sameOrigin(r *http.Request) bool {
	o := r.Header.Get("Origin")
	if o == "" {
		return true
	}
	u, e := url.Parse(o)
	if e != nil {
		return false
	}
	scheme := "http"
	if r.TLS != nil {
		scheme = "https"
	}
	return u.Scheme == scheme && u.Host == r.Host
}
func (w *Web) login(rw http.ResponseWriter, r *http.Request) {
	if !sameOrigin(r) {
		JSONError(rw, 403, "请求来源不匹配")
		return
	}
	ip, _, _ := net.SplitHostPort(r.RemoteAddr)
	now := time.Now()
	w.mu.Lock()
	for k, v := range w.attempts {
		if now.After(v.until) {
			delete(w.attempts, k)
		}
	}
	for k, v := range w.sessions {
		if now.After(v.expires) {
			delete(w.sessions, k)
		}
	}
	a := w.attempts[ip]
	if a.count >= 5 && now.Before(a.until) {
		w.mu.Unlock()
		JSONError(rw, 429, "尝试过于频繁，请一分钟后重试")
		return
	}
	if len(w.attempts) >= 512 {
		w.mu.Unlock()
		JSONError(rw, 429, "请稍后重试")
		return
	}
	a.count++
	a.until = now.Add(time.Minute)
	w.attempts[ip] = a
	w.mu.Unlock()
	var in struct{ Password string }
	if json.NewDecoder(http.MaxBytesReader(rw, r.Body, 4096)).Decode(&in) != nil {
		JSONError(rw, 400, "请求格式错误")
		return
	}
	h := sha256.Sum256([]byte(in.Password))
	if subtle.ConstantTimeCompare(h[:], w.password[:]) != 1 {
		JSONError(rw, 401, "密码错误")
		return
	}
	id := randomToken()
	s := session{csrf: randomToken(), expires: now.Add(8 * time.Hour)}
	w.mu.Lock()
	if old, err := r.Cookie("rock_panel_session"); err == nil {
		delete(w.sessions, old.Value)
	}
	if len(w.sessions) >= 5 {
		w.mu.Unlock()
		JSONError(rw, 429, "已达到 5 个登录会话上限")
		return
	}
	w.sessions[id] = s
	delete(w.attempts, ip)
	w.mu.Unlock()
	http.SetCookie(rw, &http.Cookie{Name: "rock_panel_session", Value: id, Path: "/", HttpOnly: true, Secure: r.TLS != nil, SameSite: http.SameSiteStrictMode, MaxAge: 8 * 3600})
	WriteJSON(rw, 200, map[string]any{"authenticated": true, "csrf": s.csrf, "version": Version})
}
func (w *Web) authorize(rw http.ResponseWriter, r *http.Request) bool {
	_, s, ok := w.lookup(r)
	if !ok {
		JSONError(rw, 401, "请先登录")
		return false
	}
	if r.Method != "GET" && r.Method != "HEAD" && (!sameOrigin(r) || subtle.ConstantTimeCompare([]byte(r.Header.Get("X-CSRF-Token")), []byte(s.csrf)) != 1) {
		JSONError(rw, 403, "安全令牌失效，请刷新页面后重试")
		return false
	}
	return true
}
func (w *Web) logout(rw http.ResponseWriter, r *http.Request) {
	if !w.authorize(rw, r) {
		return
	}
	id, _, _ := w.lookup(r)
	w.mu.Lock()
	delete(w.sessions, id)
	w.mu.Unlock()
	http.SetCookie(rw, &http.Cookie{Name: "rock_panel_session", Value: "", Path: "/", HttpOnly: true, MaxAge: -1, SameSite: http.SameSiteStrictMode})
	WriteJSON(rw, 200, map[string]bool{"authenticated": false})
}
func (w *Web) agent(rw http.ResponseWriter, r *http.Request) {
	if !w.authorize(rw, r) {
		return
	}
	limit := int64(1 << 20)
	if r.URL.Path == "/api/v1/proxy/import" || r.URL.Path == "/api/v1/proxy/profiles/import" {
		limit = 9 << 20
	}
	if r.Method == "PUT" && strings.Contains(r.URL.Path, "/files/upload/") {
		limit = 8 << 20
	}
	if r.URL.Path == "/api/v1/docker/images/load" || r.URL.Path == "/api/v1/docker/build" {
		limit = 64 << 30
	}
	r.Body = http.MaxBytesReader(rw, r.Body, limit)
	w.proxy.ServeHTTP(rw, r)
}
func (w *Web) headers(next http.Handler) http.Handler {
	return http.HandlerFunc(func(rw http.ResponseWriter, r *http.Request) {
		rw.Header().Set("X-Content-Type-Options", "nosniff")
		rw.Header().Set("X-Frame-Options", "DENY")
		rw.Header().Set("Referrer-Policy", "same-origin")
		rw.Header().Set("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
		next.ServeHTTP(rw, r)
	})
}
func (w *Web) static(rw http.ResponseWriter, r *http.Request) {
	if r.Method != "GET" && r.Method != "HEAD" {
		http.Error(rw, "method not allowed", 405)
		return
	}
	p := strings.TrimPrefix(path.Clean("/"+r.URL.Path), "/")
	if p == "" {
		p = "index.html"
	}
	if _, err := fs.Stat(w.cfg.Assets, p); err != nil {
		if path.Ext(p) != "" {
			http.NotFound(rw, r)
			return
		}
		p = "index.html"
	}
	rw.Header().Set("Content-Type", mime.TypeByExtension(path.Ext(p)))
	if strings.HasPrefix(p, "assets/") {
		rw.Header().Set("Cache-Control", "public,max-age=31536000,immutable")
	} else {
		rw.Header().Set("Cache-Control", "no-cache")
	}
	if strings.Contains(r.Header.Get("Accept-Encoding"), "gzip") {
		if _, e := fs.Stat(w.cfg.Assets, p+".gz"); e == nil {
			p += ".gz"
			rw.Header().Set("Content-Encoding", "gzip")
			rw.Header().Set("Vary", "Accept-Encoding")
		}
	}
	f, e := w.cfg.Assets.Open(p)
	if e != nil {
		http.NotFound(rw, r)
		return
	}
	defer f.Close()
	info, _ := f.Stat()
	if seeker, ok := f.(io.ReadSeeker); ok {
		http.ServeContent(rw, r, p, info.ModTime(), seeker)
		return
	}
	_, _ = io.Copy(rw, f)
}
