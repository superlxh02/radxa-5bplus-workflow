package server

import (
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"testing/fstest"
)

const testUsers = `{"users":[
 {"username":"dev","password":"viewer-pass-123","role":"viewer"},
 {"username":"admin","password":"admin-pass-123","role":"admin"}]}`

func writeUsers(t *testing.T, body string) string {
	t.Helper()
	p := filepath.Join(t.TempDir(), "users")
	if e := os.WriteFile(p, []byte(body), 0600); e != nil {
		t.Fatal(e)
	}
	return p
}

type gateway struct {
	t    *testing.T
	h    http.Handler
	call func(method, p, body string, cookie *http.Cookie, csrf, origin string) *httptest.ResponseRecorder
}

func newGateway(t *testing.T) *gateway {
	t.Helper()
	dir, err := os.MkdirTemp("/tmp", "rkp-test-")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.RemoveAll(dir) })
	socket := filepath.Join(dir, "agent.sock")
	l, e := net.Listen("unix", socket)
	if e != nil {
		t.Fatal(e)
	}
	backend := &http.Server{Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		WriteJSON(w, 200, map[string]string{"path": r.URL.Path, "method": r.Method})
	})}
	go backend.Serve(l)
	t.Cleanup(func() {
		backend.Close()
		l.Close()
	})
	users := writeUsers(t, testUsers)
	h, e := New(Config{Socket: socket, UsersFile: users, Assets: fstest.MapFS{"index.html": &fstest.MapFile{Data: []byte("test UI")}}})
	if e != nil {
		t.Fatal(e)
	}
	call := func(method, p, body string, cookie *http.Cookie, csrf, origin string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(method, "http://panel:12345"+p, strings.NewReader(body))
		req.RemoteAddr = "192.168.50.2:54213"
		if cookie != nil {
			req.AddCookie(cookie)
		}
		if csrf != "" {
			req.Header.Set("X-CSRF-Token", csrf)
		}
		if origin != "" {
			req.Header.Set("Origin", origin)
		}
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec
	}
	return &gateway{t: t, h: h, call: call}
}

func (g *gateway) login(username, password string) (*http.Cookie, map[string]any) {
	g.t.Helper()
	r := g.call("POST", "/api/v1/login", `{"username":"`+username+`","password":"`+password+`"}`, nil, "", "http://panel:12345")
	if r.Code != 200 {
		g.t.Fatalf("login %s: %d %s", username, r.Code, r.Body.String())
	}
	cookies := r.Result().Cookies()
	if len(cookies) != 1 || !cookies[0].HttpOnly || cookies[0].SameSite != http.SameSiteStrictMode {
		g.t.Fatal("invalid session cookie")
	}
	var out map[string]any
	if e := json.Unmarshal(r.Body.Bytes(), &out); e != nil {
		g.t.Fatal(e)
	}
	return cookies[0], out
}

func decodeBody(t *testing.T, r *httptest.ResponseRecorder) map[string]any {
	t.Helper()
	var out map[string]any
	if e := json.Unmarshal(r.Body.Bytes(), &out); e != nil {
		t.Fatalf("%v: %s", e, r.Body.String())
	}
	return out
}

func TestGatewayAuthenticationAndCSRF(t *testing.T) {
	g := newGateway(t)
	if r := g.call("GET", "/api/v1/snapshot", "", nil, "", ""); r.Code != 401 {
		t.Fatalf("unauthed got %d", r.Code)
	}
	if r := g.call("POST", "/api/v1/login", `{"username":"admin","password":"admin-pass-123"}`, nil, "", "https://evil.invalid"); r.Code != 403 {
		t.Fatalf("cross-origin got %d", r.Code)
	}
	for _, body := range []string{
		`{"username":"admin","password":"wrong"}`,
		`{"username":"nobody","password":"admin-pass-123"}`,
	} {
		r := g.call("POST", "/api/v1/login", body, nil, "", "http://panel:12345")
		if r.Code != 401 || decodeBody(t, r)["error"] != "用户名或密码错误" {
			t.Fatalf("bad credentials %d %s", r.Code, r.Body.String())
		}
	}
	adminCookie, login := g.login("admin", "admin-pass-123")
	if login["authenticated"] != true || login["user"] != "admin" || login["role"] != "admin" || login["version"] != Version {
		t.Fatalf("login payload %v", login)
	}
	csrf, _ := login["csrf"].(string)
	if csrf == "" {
		t.Fatal("missing csrf")
	}
	session := decodeBody(t, g.call("GET", "/api/v1/session", "", adminCookie, "", ""))
	if session["authenticated"] != true || session["user"] != "admin" || session["role"] != "admin" || session["csrf"] != csrf || session["version"] != Version {
		t.Fatalf("session payload %v", session)
	}
	if r := g.call("POST", "/api/v1/files/mkdir", `{"path":"/tmp/example"}`, adminCookie, "", ""); r.Code != 403 {
		t.Fatalf("missing CSRF got %d", r.Code)
	}
	if r := g.call("POST", "/api/v1/files/mkdir", `{"path":"/tmp/example"}`, adminCookie, csrf, "http://panel:12345"); r.Code != 200 || !strings.Contains(r.Body.String(), "/api/v1/files/mkdir") {
		t.Fatalf("proxy %d %s", r.Code, r.Body.String())
	}

	viewerCookie, viewerLogin := g.login("dev", "viewer-pass-123")
	viewerCSRF, _ := viewerLogin["csrf"].(string)
	if viewerLogin["user"] != "dev" || viewerLogin["role"] != "viewer" || viewerCSRF == "" {
		t.Fatalf("viewer login payload %v", viewerLogin)
	}
	if r := g.call("GET", "/api/v1/snapshot", "", viewerCookie, "", ""); r.Code != 200 {
		t.Fatalf("viewer GET got %d %s", r.Code, r.Body.String())
	}
	for _, req := range []struct{ method, p, body string }{
		{"POST", "/api/v1/files/mkdir", `{"path":"/tmp/example"}`},
		{"PUT", "/api/v1/files/upload/abc?offset=0", "chunk"},
		{"DELETE", "/api/v1/files/remove", `{"paths":["/tmp/x"]}`},
		{"PATCH", "/api/v1/docker/containers/x", `{}`},
	} {
		r := g.call(req.method, req.p, req.body, viewerCookie, viewerCSRF, "http://panel:12345")
		if r.Code != 403 || decodeBody(t, r)["error"] != "只读账号仅可查看，不能执行操作" {
			t.Fatalf("viewer %s %s got %d %s", req.method, req.p, r.Code, r.Body.String())
		}
	}
	if r := g.call("POST", "/api/v1/logout", "{}", viewerCookie, "", "http://panel:12345"); r.Code != 403 {
		t.Fatalf("viewer logout without CSRF got %d", r.Code)
	}
	if r := g.call("POST", "/api/v1/logout", "{}", viewerCookie, viewerCSRF, ""); r.Code != 200 {
		t.Fatalf("viewer logout got %d %s", r.Code, r.Body.String())
	}
	if r := g.call("GET", "/api/v1/snapshot", "", viewerCookie, "", ""); r.Code != 401 {
		t.Fatal("logged-out viewer cookie accepted")
	}

	if r := g.call("POST", "/api/v1/logout", "{}", adminCookie, csrf, ""); r.Code != 200 {
		t.Fatal(r.Code)
	}
	if r := g.call("GET", "/api/v1/snapshot", "", adminCookie, "", ""); r.Code != 401 {
		t.Fatal("logged-out admin cookie accepted")
	}
	session = decodeBody(t, g.call("GET", "/api/v1/session", "", nil, "", ""))
	if session["authenticated"] != false || session["version"] != Version {
		t.Fatalf("anonymous session %v", session)
	}
	if _, ok := session["user"]; ok {
		t.Fatalf("anonymous session leaks user %v", session)
	}
	if r := g.call("GET", "/cpu", "", nil, "", ""); r.Code != 200 || r.Body.String() != "test UI" {
		t.Fatal("SPA fallback")
	}
}

func TestLoginRateLimit(t *testing.T) {
	h, e := New(Config{UsersFile: writeUsers(t, testUsers), Assets: fstest.MapFS{"index.html": &fstest.MapFile{Data: []byte("UI")}}})
	if e != nil {
		t.Fatal(e)
	}
	for i := 0; i < 6; i++ {
		r := httptest.NewRequest("POST", "http://panel/api/v1/login", strings.NewReader(`{"username":"admin","password":"wrong"}`))
		r.RemoteAddr = "192.0.2.1:1234"
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		want := 401
		if i == 5 {
			want = 429
		}
		if w.Code != want {
			b, _ := io.ReadAll(w.Result().Body)
			t.Fatal(i, w.Code, string(b))
		}
	}
}

func TestSessionLimit(t *testing.T) {
	h, e := New(Config{UsersFile: writeUsers(t, testUsers), Assets: fstest.MapFS{"index.html": &fstest.MapFile{Data: []byte("UI")}}})
	if e != nil {
		t.Fatal(e)
	}
	login := func(i int) int {
		r := httptest.NewRequest("POST", "http://panel/api/v1/login", strings.NewReader(`{"username":"admin","password":"admin-pass-123"}`))
		// Distinct source IPs so the per-IP login limit never interferes.
		r.RemoteAddr = "198.51.100." + string(rune('1'+i)) + ":1234"
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		return w.Code
	}
	for i := 0; i < 5; i++ {
		if code := login(i); code != 200 {
			t.Fatalf("login %d got %d", i, code)
		}
	}
	if code := login(5); code != 429 {
		t.Fatalf("sixth login got %d", code)
	}
}

func TestUsersFileValidation(t *testing.T) {
	for name, body := range map[string]string{
		"not json":       `{`,
		"no users":       `{"users":[]}`,
		"empty name":     `{"users":[{"username":" ","password":"p","role":"viewer"}]}`,
		"bad role":       `{"users":[{"username":"dev","password":"p","role":"root"}]}`,
		"missing role":   `{"users":[{"username":"dev","password":"p"}]}`,
		"duplicate name": `{"users":[{"username":"dev","password":"p","role":"viewer"},{"username":"dev","password":"q","role":"admin"}]}`,
	} {
		if _, e := New(Config{UsersFile: writeUsers(t, body), Assets: fstest.MapFS{}}); e == nil {
			t.Fatalf("%s: expected error", name)
		}
	}
	path := filepath.Join(t.TempDir(), "absent")
	h, e := New(Config{UsersFile: path, Assets: fstest.MapFS{}})
	if e == nil || h != nil {
		t.Fatalf("missing users file: handler=%v err=%v", h, e)
	}
	secret := `{"users":[{"username":"dev","password":"super-secret-password","role":"root"}]}`
	if _, e := New(Config{UsersFile: writeUsers(t, secret), Assets: fstest.MapFS{}}); e == nil || strings.Contains(e.Error(), "super-secret-password") {
		t.Fatalf("invalid role error leaks or accepts: %v", e)
	}
}
