package manage

import (
	"bytes"
	"encoding/binary"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestDockerLogs(t *testing.T) {
	var b bytes.Buffer
	for i, s := range []string{"hello\n", "error\n"} {
		header := make([]byte, 8)
		header[0] = byte(i + 1)
		binary.BigEndian.PutUint32(header[4:], uint32(len(s)))
		b.Write(header)
		b.WriteString(s)
	}
	if got := dockerLogs(b.Bytes()); got != "hello\nerror\n" {
		t.Fatal(got)
	}
	if got := dockerLogs([]byte("tty logs")); got != "tty logs" {
		t.Fatal(got)
	}
}
func TestRejectUnboundedDockerInput(t *testing.T) {
	s := New(Config{})
	m := http.NewServeMux()
	s.Register(m)
	for _, u := range []string{"/api/v1/docker/containers/../../../stop", "/api/v1/docker/containers/not-an-id/stop"} {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", u, strings.NewReader("{}"))
		m.ServeHTTP(w, r)
		if w.Code == 200 {
			t.Fatalf("accepted %s", u)
		}
	}
}
