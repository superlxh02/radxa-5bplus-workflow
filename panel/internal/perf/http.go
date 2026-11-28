package perf

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"
)

func (s *Service) Register(mux *http.ServeMux) {
	mux.HandleFunc("GET /api/v1/perf/capabilities", s.capabilities)
	mux.HandleFunc("GET /api/v1/perf/tools", s.capabilities)
	mux.HandleFunc("GET /api/v1/perf/jobs", s.listJobs)
	mux.HandleFunc("POST /api/v1/perf/jobs", s.startJob)
	mux.HandleFunc("GET /api/v1/perf/jobs/{id}", s.getJob)
	mux.HandleFunc("GET /api/v1/perf/jobs/{id}/events", s.streamEvents)
	mux.HandleFunc("GET /api/v1/perf/jobs/{id}/artifacts/{name...}", s.artifact)
	mux.HandleFunc("POST /api/v1/perf/jobs/{id}/stop", s.stopJob)
	mux.HandleFunc("DELETE /api/v1/perf/jobs/{id}", s.deleteJob)
}

func (s *Service) capabilities(w http.ResponseWriter, r *http.Request) {
	raw, err := s.Call(r.Context(), map[string]any{"op": "tools"})
	if err != nil {
		writeErr(w, err)
		return
	}
	jsonOut(w, raw)
}

func (s *Service) listJobs(w http.ResponseWriter, r *http.Request) {
	limit := 30
	if value, err := strconv.Atoi(r.URL.Query().Get("limit")); err == nil && value > 0 && value <= 100 {
		limit = value
	}
	raw, err := s.Call(r.Context(), map[string]any{"op": "list", "limit": limit})
	if err != nil {
		writeErr(w, err)
		return
	}
	jsonOut(w, raw)
}

func (s *Service) startJob(w http.ResponseWriter, r *http.Request) {
	var request map[string]any
	if err := decode(r, &request); err != nil {
		writeErr(w, err)
		return
	}
	raw, err := s.Call(r.Context(), map[string]any{"op": "start", "request": request})
	if err != nil {
		writeErr(w, err)
		return
	}
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(http.StatusCreated)
	_, _ = w.Write(raw)
}

func (s *Service) getJob(w http.ResponseWriter, r *http.Request) {
	raw, err := s.Call(r.Context(), map[string]any{"op": "get", "jobId": r.PathValue("id")})
	if err != nil {
		writeErr(w, err)
		return
	}
	jsonOut(w, raw)
}

func (s *Service) stopJob(w http.ResponseWriter, r *http.Request) {
	raw, err := s.Call(r.Context(), map[string]any{"op": "stop", "jobId": r.PathValue("id")})
	if err != nil {
		writeErr(w, err)
		return
	}
	jsonOut(w, raw)
}

func (s *Service) deleteJob(w http.ResponseWriter, r *http.Request) {
	raw, err := s.Call(r.Context(), map[string]any{"op": "delete", "jobId": r.PathValue("id")})
	if err != nil {
		writeErr(w, err)
		return
	}
	jsonOut(w, raw)
}

// streamEvents keeps one HTTP response open and polls the runner.  A 700ms
// cadence is cheap because each job is local to the board and there is at most
// one heavy job at a time.
func (s *Service) streamEvents(w http.ResponseWriter, r *http.Request) {
	flusher, ok := w.(http.Flusher)
	if !ok {
		writeErr(w, errors.New("当前连接不支持流式输出"))
		return
	}
	w.Header().Set("Content-Type", "text/event-stream; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Accel-Buffering", "no")
	w.WriteHeader(http.StatusOK)
	start, _ := strconv.Atoi(r.URL.Query().Get("start"))
	if start < 0 {
		start = 0
	}
	offset := start
	status := ""
	for {
		raw, err := s.Call(r.Context(), map[string]any{"op": "events", "jobId": r.PathValue("id"), "start": offset, "limit": 500})
		if err != nil {
			writeSSE(w, "error", map[string]any{"error": err.Error()})
			flusher.Flush()
			return
		}
		var result struct {
			Events []map[string]any `json:"events"`
			Next   *int             `json:"next"`
			Job    struct {
				Status string `json:"status"`
			} `json:"job"`
		}
		if err := json.Unmarshal(raw, &result); err != nil {
			writeSSE(w, "error", map[string]any{"error": "事件格式错误"})
			flusher.Flush()
			return
		}
		for _, event := range result.Events {
			writeSSE(w, "event", event)
		}
		flusher.Flush()
		if result.Next != nil {
			offset = *result.Next
		} else {
			offset += len(result.Events)
		}
		status = result.Job.Status
		if status != "queued" && status != "running" {
			writeSSE(w, "end", map[string]any{"status": status})
			flusher.Flush()
			return
		}
		select {
		case <-r.Context().Done():
			return
		case <-time.After(700 * time.Millisecond):
		}
	}
}

func (s *Service) artifact(w http.ResponseWriter, r *http.Request) {
	jobID := r.PathValue("id")
	name := r.PathValue("name")
	if name == "" || strings.Contains(name, "..") {
		writeErr(w, errors.New("附件名称无效"))
		return
	}
	first, err := s.Call(r.Context(), map[string]any{"op": "artifact", "jobId": jobID, "name": name, "offset": 0, "limit": 1 << 20})
	if err != nil {
		writeErr(w, err)
		return
	}
	var chunk struct {
		Base64 string `json:"base64"`
		Next   *int   `json:"next"`
		Size   int64  `json:"size"`
	}
	if err := json.Unmarshal(first, &chunk); err != nil {
		writeErr(w, errors.New("附件返回格式错误"))
		return
	}
	w.Header().Set("Content-Type", mimeFor(name))
	w.Header().Set("Content-Disposition", fmt.Sprintf("attachment; filename=%q", safeFilename(name)))
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Length", strconv.FormatInt(chunk.Size, 10))
	offset := 0
	for {
		data, err := base64.StdEncoding.DecodeString(chunk.Base64)
		if err != nil {
			return
		}
		if _, err := w.Write(data); err != nil {
			return
		}
		offset = int(chunk.Size)
		if chunk.Next == nil {
			return
		}
		offset = *chunk.Next
		raw, err := s.Call(r.Context(), map[string]any{"op": "artifact", "jobId": jobID, "name": name, "offset": offset, "limit": 1 << 20})
		if err != nil {
			return
		}
		chunk = struct {
			Base64 string `json:"base64"`
			Next   *int   `json:"next"`
			Size   int64  `json:"size"`
		}{}
		if err := json.Unmarshal(raw, &chunk); err != nil {
			return
		}
	}
}

func writeSSE(w http.ResponseWriter, event string, value any) {
	data, _ := json.Marshal(value)
	fmt.Fprintf(w, "event: %s\ndata: %s\n\n", event, data)
}

func safeFilename(name string) string {
	name = strings.ReplaceAll(name, "/", "_")
	name = strings.ReplaceAll(name, `"`, "")
	return name
}

func mimeFor(name string) string {
	switch {
	case strings.HasSuffix(name, ".pcap"):
		return "application/vnd.tcpdump.pcap"
	case strings.HasSuffix(name, ".json"):
		return "application/json; charset=utf-8"
	case strings.HasSuffix(name, ".txt"), strings.HasSuffix(name, ".log"):
		return "text/plain; charset=utf-8"
	default:
		return "application/octet-stream"
	}
}

func decode(r *http.Request, value any) error {
	defer r.Body.Close()
	decoder := json.NewDecoder(io.LimitReader(r.Body, 128<<10))
	if err := decoder.Decode(value); err != nil {
		return fail(http.StatusBadRequest, "无效的 JSON 请求")
	}
	return nil
}

func jsonOut(w http.ResponseWriter, raw json.RawMessage) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(raw)
}

type apiError struct {
	code    int
	message string
}

func (e *apiError) Error() string { return e.message }

func fail(code int, message string) error { return &apiError{code: code, message: message} }

func writeErr(w http.ResponseWriter, err error) {
	code := http.StatusInternalServerError
	message := "性能分析操作失败"
	var ae *apiError
	var re *RPCError
	switch {
	case errors.As(err, &ae):
		code, message = ae.code, ae.message
	case errors.As(err, &re):
		message = re.Message
		switch re.Code {
		case "invalid", "unknown_op":
			code = http.StatusBadRequest
		case "not_found":
			code = http.StatusNotFound
		case "permission":
			code = http.StatusForbidden
		case "busy":
			code = http.StatusConflict
		case "unavailable":
			code = http.StatusServiceUnavailable
		case "timeout":
			code = http.StatusGatewayTimeout
		case "too_large":
			code = http.StatusRequestEntityTooLarge
		default:
			code = http.StatusBadGateway
		}
	case errors.Is(err, context.Canceled):
		return
	}
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(map[string]string{"error": message})
}
