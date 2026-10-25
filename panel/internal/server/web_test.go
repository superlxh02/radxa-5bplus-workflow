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

func TestGatewayAuthenticationAndCSRF(t *testing.T) {
	dir, err := os.MkdirTemp("/tmp", "rkp-test-")
	if err != nil {
		t.Fatal(err)
	}
	defer os.RemoveAll(dir)
	secret := filepath.Join(dir, "password")
	if e := os.WriteFile(secret, []byte("test-password-that-is-not-used-in-production"), 0600); e != nil {
		t.Fatal(e)
	}
	socket := filepath.Join(dir, "agent.sock")
	l, e := net.Listen("unix", socket)
	if e != nil {
		t.Fatal(e)
	}
	defer l.Close()
	backend := &http.Server{Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		WriteJSON(w, 200, map[string]string{"path": r.URL.Path, "method": r.Method})
	})}
	go backend.Serve(l)
	defer backend.Close()
	h, e := New(Config{Socket: socket, PasswordFile: secret, Assets: fstest.MapFS{"index.html": &fstest.MapFile{Data: []byte("test UI")}}})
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
	if r := call("GET", "/api/v1/snapshot", "", nil, "", ""); r.Code != 401 {
		t.Fatalf("unauthed got %d", r.Code)
	}
	if r := call("POST", "/api/v1/login", `{"password":"test-password-that-is-not-used-in-production"}`, nil, "", "https://evil.invalid"); r.Code != 403 {
		t.Fatalf("cross-origin got %d", r.Code)
	}
	r := call("POST", "/api/v1/login", `{"password":"test-password-that-is-not-used-in-production"}`, nil, "", "http://panel:12345")
	if r.Code != 200 {
		t.Fatal(r.Code, r.Body.String())
	}
	cookies := r.Result().Cookies()
	if len(cookies) != 1 || !cookies[0].HttpOnly || cookies[0].SameSite != http.SameSiteStrictMode {
		t.Fatal("invalid session cookie")
	}
	var session map[string]any
	if e = json.Unmarshal(r.Body.Bytes(), &session); e != nil {
		t.Fatal(e)
	}
	csrf := session["csrf"].(string)
	if r = call("POST", "/api/v1/files/mkdir", `{"path":"/tmp/example"}`, cookies[0], "", ""); r.Code != 403 {
		t.Fatalf("missing CSRF got %d", r.Code)
	}
	if r = call("POST", "/api/v1/files/mkdir", `{"path":"/tmp/example"}`, cookies[0], csrf, "http://panel:12345"); r.Code != 200 || !strings.Contains(r.Body.String(), "/api/v1/files/mkdir") {
		t.Fatalf("proxy %d %s", r.Code, r.Body.String())
	}
	if r = call("POST", "/api/v1/logout", "{}", cookies[0], csrf, ""); r.Code != 200 {
		t.Fatal(r.Code)
	}
	if r = call("GET", "/api/v1/snapshot", "", cookies[0], "", ""); r.Code != 401 {
		t.Fatal("logged-out cookie accepted")
	}
	if r = call("GET", "/cpu", "", nil, "", ""); r.Code != 200 || r.Body.String() != "test UI" {
		t.Fatal("SPA fallback")
	}
}

func TestLoginRateLimit(t *testing.T) {
	d := t.TempDir()
	p := filepath.Join(d, "password")
	_ = os.WriteFile(p, []byte("correct-long-password"), 0600)
	h, e := New(Config{PasswordFile: p, Assets: fstest.MapFS{"index.html": &fstest.MapFile{Data: []byte("UI")}}})
	if e != nil {
		t.Fatal(e)
	}
	for i := 0; i < 6; i++ {
		r := httptest.NewRequest("POST", "http://panel/api/v1/login", strings.NewReader(`{"password":"wrong"}`))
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
