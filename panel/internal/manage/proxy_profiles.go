package manage

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"regexp"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

var proxyProfileID = regexp.MustCompile(`^[a-f0-9]{24}$`)

func (s *Service) registerProxyProfiles(m *http.ServeMux) {
	m.HandleFunc("GET /api/v1/proxy/profiles", s.proxyProfilesList)
	m.HandleFunc("POST /api/v1/proxy/profiles/import", s.proxyProfilesImport)
	m.HandleFunc("POST /api/v1/proxy/profiles/{id}/{action}", s.proxyProfileAction)
	m.HandleFunc("DELETE /api/v1/proxy/profiles/{id}", s.proxyProfileRemove)
	m.HandleFunc("GET /api/v1/proxy/nodes", s.proxyNodes)
	m.HandleFunc("POST /api/v1/proxy/nodes/{action}", s.proxyNodeAction)
}

func validProfileName(name string) bool {
	name = strings.TrimSpace(name)
	if utf8.RuneCountInString(name) < 1 || utf8.RuneCountInString(name) > 80 {
		return false
	}
	for _, c := range name {
		if unicode.IsControl(c) {
			return false
		}
	}
	return true
}

func profileJSON(w http.ResponseWriter, r *http.Request, limit int64, v any) bool {
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, limit))
	d.DisallowUnknownFields()
	if e := d.Decode(v); e != nil {
		fail(w, errors.New("请求格式错误或内容超过大小限制"))
		return false
	}
	if d.Decode(&struct{}{}) != io.EOF {
		fail(w, errors.New("请求必须只有一个 JSON 对象"))
		return false
	}
	return true
}

func (s *Service) proxyProfileCall(w http.ResponseWriter, r *http.Request, in map[string]any, mutation bool) {
	in["module"] = "proxy"
	raw, e := s.host(r.Context(), in)
	if e != nil {
		fail(w, e)
		return
	}
	if mutation {
		s.mu.Lock()
		s.proxyAt = time.Time{}
		s.mu.Unlock()
	}
	write(w, http.StatusOK, raw)
}

func (s *Service) proxyProfilesList(w http.ResponseWriter, r *http.Request) {
	s.proxyProfileCall(w, r, map[string]any{"action": "profile-list"}, false)
}

func (s *Service) proxyProfilesImport(w http.ResponseWriter, r *http.Request) {
	var in struct{ Name, URL, Source string }
	if !profileJSON(w, r, 9<<20, &in) {
		return
	}
	if !validProfileName(in.Name) || (in.URL == "") == (in.Source == "") || len(in.URL) > 16384 || len(in.Source) > 8<<20 {
		fail(w, errors.New("名称须为 1–80 个字符；填写一个订阅地址或不超过 8 MiB 的 YAML 内容"))
		return
	}
	s.proxyProfileCall(w, r, map[string]any{"action": "profile-import", "name": in.Name, "url": in.URL, "source": in.Source}, true)
}

func (s *Service) proxyProfileAction(w http.ResponseWriter, r *http.Request) {
	id, action := r.PathValue("id"), r.PathValue("action")
	if !proxyProfileID.MatchString(id) || (action != "activate" && action != "update" && action != "rename") {
		fail(w, errors.New("档案标识或操作无效"))
		return
	}
	var in struct{ Name string }
	if !profileJSON(w, r, 8192, &in) {
		return
	}
	if action == "rename" && !validProfileName(in.Name) {
		fail(w, errors.New("档案名称须为 1–80 个字符，且不能含控制字符"))
		return
	}
	s.proxyProfileCall(w, r, map[string]any{"action": "profile-" + action, "id": id, "name": in.Name}, true)
}

func (s *Service) proxyProfileRemove(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if !proxyProfileID.MatchString(id) {
		fail(w, errors.New("档案标识无效"))
		return
	}
	s.proxyProfileCall(w, r, map[string]any{"action": "profile-remove", "id": id}, true)
}

func (s *Service) proxyNodes(w http.ResponseWriter, r *http.Request) {
	s.proxyProfileCall(w, r, map[string]any{"action": "nodes"}, false)
}

func (s *Service) proxyNodeAction(w http.ResponseWriter, r *http.Request) {
	action := r.PathValue("action")
	if action != "select" && action != "delay" {
		fail(w, errors.New("节点操作无效"))
		return
	}
	var in struct{ Node string }
	if !profileJSON(w, r, 8192, &in) {
		return
	}
	if !utf8.ValidString(in.Node) || utf8.RuneCountInString(in.Node) == 0 || utf8.RuneCountInString(in.Node) > 512 {
		fail(w, errors.New("节点名称无效"))
		return
	}
	s.proxyProfileCall(w, r, map[string]any{"action": "node-" + action, "node": in.Node}, action == "select")
}
