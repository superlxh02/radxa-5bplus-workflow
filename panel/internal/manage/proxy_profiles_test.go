package manage

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestProfileNames(t *testing.T) {
	for _, name := range []string{"厂商订阅", " Profile A ", strings.Repeat("名", 80)} {
		if !validProfileName(name) {
			t.Errorf("valid name rejected: %q", name)
		}
	}
	for _, name := range []string{"", " \t", "a\nb", "a\x7fb", "a\u0085b", strings.Repeat("名", 81)} {
		if validProfileName(name) {
			t.Errorf("invalid name accepted: %q", name)
		}
	}
}

func TestProfileJSONEnforcesOneBoundedObject(t *testing.T) {
	for _, input := range []string{`{"name":"a"} {"name":"b"}`, `{"name":"a","url":"secret"}`, `{"name":5}`, `{"name":"` + strings.Repeat("a", 80) + `"}`} {
		var value struct{ Name string }
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", "/", strings.NewReader(input))
		if profileJSON(w, r, 64, &value) {
			t.Errorf("invalid or oversized JSON accepted: %q", input)
		}
		if strings.Contains(w.Body.String(), "secret") {
			t.Fatal("request content leaked in JSON error")
		}
	}
	var value struct{ Name string }
	if !profileJSON(httptest.NewRecorder(), httptest.NewRequest("POST", "/", strings.NewReader(`{"name":"厂商"}`)), 64, &value) || value.Name != "厂商" {
		t.Fatal("valid UTF-8 JSON rejected")
	}
}

func TestProfileRoutesRejectInvalidInputsBeforeHostCall(t *testing.T) {
	s := New(Config{})
	mux := http.NewServeMux()
	s.registerProxyProfiles(mux)
	const id = "0123456789abcdef01234567"
	cases := []struct{ method, path, body string }{
		{"POST", "/api/v1/proxy/profiles/import", `{"name":"厂商","url":"https://example.invalid/secret","source":"proxies: []"}`},
		{"POST", "/api/v1/proxy/profiles/import", `{"name":"","source":"proxies: []"}`},
		{"POST", "/api/v1/proxy/profiles/import", `{"name":"A","path":"/etc/shadow"}`},
		{"POST", "/api/v1/proxy/profiles/invalid/activate", `{}`},
		{"POST", "/api/v1/proxy/profiles/" + id + "/rename", `{"name":""}`},
		{"POST", "/api/v1/proxy/profiles/" + id + "/exec", `{}`},
		{"DELETE", "/api/v1/proxy/profiles/invalid", ``},
		{"POST", "/api/v1/proxy/nodes/exec", `{"node":"x"}`},
		{"POST", "/api/v1/proxy/nodes/select", `{"node":""}`},
		{"POST", "/api/v1/proxy/nodes/delay", `{"node":5}`},
		{"POST", "/api/v1/proxy/nodes/select", `{"node":"x","command":"rm"}`},
	}
	for _, tc := range cases {
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, httptest.NewRequest(tc.method, tc.path, strings.NewReader(tc.body)))
		if w.Code != http.StatusBadRequest {
			t.Errorf("%s %s status=%d", tc.method, tc.path, w.Code)
		}
		var result map[string]any
		if json.Unmarshal(w.Body.Bytes(), &result) != nil || result["error"] == nil {
			t.Errorf("%s returned no JSON error: %s", tc.path, w.Body.String())
		}
		if strings.Contains(w.Body.String(), "凭据") || strings.Contains(w.Body.String(), "secret") {
			t.Errorf("invalid request reached host call or leaked content: %s", w.Body.String())
		}
	}
}
