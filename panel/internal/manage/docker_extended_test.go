package manage

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"reflect"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

const extendedContainerID = "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789"

type extendedFixture struct {
	url    string
	client *http.Client
	ext    *dockerExtended
}

func newExtendedFixture(t *testing.T, handler http.HandlerFunc) *extendedFixture {
	t.Helper()
	engine := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/version" {
			write(w, 200, map[string]any{"APIVersion": "1.47"})
			return
		}
		handler(w, r)
	}))
	address := strings.TrimPrefix(engine.URL, "http://")
	service := New(Config{})
	service.docker.Transport = &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
		return (&net.Dialer{Timeout: time.Second}).DialContext(ctx, "tcp", address)
	}}
	ext := newDockerExtended(service)
	mux := http.NewServeMux()
	mux.HandleFunc("POST /api/v1/docker/images/load", ext.load)
	mux.HandleFunc("POST /api/v1/docker/build", ext.build)
	mux.HandleFunc("POST /api/v1/docker/containers/create", ext.create)
	mux.HandleFunc("GET /api/v1/docker/containers/{id}/inspect", ext.inspect)
	mux.HandleFunc("GET /api/v1/docker/networks", ext.networks)
	mux.HandleFunc("GET /api/v1/docker/volumes", ext.volumes)
	server := httptest.NewServer(mux)
	t.Cleanup(func() {
		server.Close()
		ext.client.CloseIdleConnections()
		service.docker.CloseIdleConnections()
		engine.Close()
	})
	return &extendedFixture{url: server.URL + "/api/v1/docker", client: &http.Client{Timeout: 5 * time.Second}, ext: ext}
}

func (f *extendedFixture) call(t *testing.T, method, path string, body any) (int, []byte) {
	t.Helper()
	var raw []byte
	contentType := "application/json"
	if value, ok := body.([]byte); ok {
		raw, contentType = value, "application/x-tar"
	} else if body != nil {
		var err error
		raw, err = json.Marshal(body)
		if err != nil {
			t.Fatal(err)
		}
	}
	request, err := http.NewRequest(method, f.url+path, bytes.NewReader(raw))
	if err != nil {
		t.Fatal(err)
	}
	request.Header.Set("Content-Type", contentType)
	response, err := f.client.Do(request)
	if err != nil {
		t.Fatal(err)
	}
	defer response.Body.Close()
	data, err := io.ReadAll(response.Body)
	if err != nil {
		t.Fatal(err)
	}
	return response.StatusCode, data
}

func decodeExtended(t *testing.T, body []byte) map[string]any {
	t.Helper()
	var value map[string]any
	if err := json.Unmarshal(body, &value); err != nil {
		t.Fatalf("invalid JSON %q: %v", body, err)
	}
	return value
}

func extendedFrames(t *testing.T, raw []byte) []map[string]any {
	t.Helper()
	var result []map[string]any
	for _, line := range bytes.Split(bytes.TrimSpace(raw), []byte{'\n'}) {
		result = append(result, decodeExtended(t, line))
	}
	return result
}

func TestDockerExtendedStreamsRawArchiveAndBuildOptions(t *testing.T) {
	archive := []byte("tar-data-with-no-reencoding\x00\xff")
	var mu sync.Mutex
	var paths []string
	var queries []url.Values
	fixture := newExtendedFixture(t, func(w http.ResponseWriter, r *http.Request) {
		data, _ := io.ReadAll(r.Body)
		if !bytes.Equal(data, archive) || r.Header.Get("Content-Type") != "application/x-tar" {
			t.Errorf("archive changed: %q %v", data, r.Header)
		}
		mu.Lock()
		paths, queries = append(paths, r.URL.Path), append(queries, r.URL.Query())
		mu.Unlock()
		if strings.HasSuffix(r.URL.Path, "/build") {
			write(w, 200, map[string]any{"aux": map[string]any{"ID": "sha256:built"}})
		} else {
			write(w, 200, map[string]any{"stream": "Loaded image: demo:offline\n"})
		}
	})
	if fixture.ext.client.Timeout != 0 {
		t.Fatal("long upload inherited total client timeout")
	}
	query := url.Values{"tag": {"demo:local"}, "dockerfile": {"nested/Dockerfile"}, "pull": {"false"}, "nocache": {"true"}, "target": {"release"}, "buildargs": {"{\"VERSION\":\"1\",\"UNSET\":null}"}}
	for _, endpoint := range []string{"/images/load", "/build?" + query.Encode()} {
		code, raw := fixture.call(t, "POST", endpoint, archive)
		frames := extendedFrames(t, raw)
		if code != 200 || len(frames) != 2 || frames[0]["type"] != "progress" || frames[1]["type"] != "complete" || frames[1]["ok"] != true {
			t.Fatalf("unexpected stream %d %s", code, raw)
		}
	}
	mu.Lock()
	defer mu.Unlock()
	if !reflect.DeepEqual(paths, []string{"/v1.47/images/load", "/v1.47/build"}) || queries[0].Get("quiet") != "false" {
		t.Fatalf("paths/queries: %v %v", paths, queries)
	}
	if got := queries[1]; got.Get("t") != "demo:local" || got.Get("dockerfile") != "nested/Dockerfile" || got.Get("pull") != "false" || got.Get("nocache") != "true" || got.Get("target") != "release" || got.Get("buildargs") != query.Get("buildargs") {
		t.Fatalf("build options changed: %v", got)
	}
}

func TestDockerExtendedProgressErrorsCannotReportSuccess(t *testing.T) {
	for _, test := range []struct {
		name string
		body string
		code int
	}{
		{"first errorDetail", "{\"errorDetail\":{\"message\":\"broken archive\"}}\n", 502},
		{"late errorDetail", "{\"status\":\"Loading\"}\n{\"errorDetail\":{\"message\":\"disk full\"}}\n", 200},
		{"errorDetail without message after marker", "{\"stream\":\"Loaded image: demo:broken\\n\"}\n{\"errorDetail\":{\"code\":500}}\n", 200},
		{"legacy error", "{\"error\":\"legacy failure\"}\n", 502},
		{"unconfirmed EOF", "{\"status\":\"Loading\"}\n", 200},
		{"empty EOF", "", 502},
		{"malformed", "not JSON\n", 502},
		{"bounded record", "{\"stream\":\"" + strings.Repeat("x", maxDockerProgressRecord) + "\"}\n", 502},
	} {
		t.Run(test.name, func(t *testing.T) {
			fixture := newExtendedFixture(t, func(w http.ResponseWriter, r *http.Request) {
				_, _ = io.Copy(io.Discard, r.Body)
				w.Header().Set("Content-Type", "application/json")
				_, _ = io.WriteString(w, test.body)
			})
			code, raw := fixture.call(t, "POST", "/images/load", []byte("tar"))
			if code != test.code || bytes.Contains(raw, []byte("\"type\":\"complete\"")) || !bytes.Contains(raw, []byte("\"error\"")) {
				t.Fatalf("false success or wrong error %d %s", code, raw)
			}
		})
	}
}

func TestDockerExtendedUploadIsForwardedBeforeEOF(t *testing.T) {
	received := make(chan struct{})
	fixture := newExtendedFixture(t, func(w http.ResponseWriter, r *http.Request) {
		head := make([]byte, 4)
		if _, err := io.ReadFull(r.Body, head); err != nil || string(head) != "head" {
			t.Errorf("raw head %q %v", head, err)
		}
		close(received)
		tail, _ := io.ReadAll(r.Body)
		if string(tail) != "tail" {
			t.Errorf("raw tail %q", tail)
		}
		write(w, 200, map[string]any{"stream": "Loaded image ID: sha256:offline\n"})
	})
	reader, writer := io.Pipe()
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	request, _ := http.NewRequestWithContext(ctx, "POST", fixture.url+"/images/load", reader)
	request.Header.Set("Content-Type", "application/octet-stream")
	done := make(chan error, 1)
	go func() {
		response, err := fixture.client.Do(request)
		if err == nil {
			_, err = io.Copy(io.Discard, response.Body)
			_ = response.Body.Close()
		}
		done <- err
	}()
	if _, err := writer.Write([]byte("head")); err != nil {
		t.Fatal(err)
	}
	select {
	case <-received:
	case <-ctx.Done():
		t.Fatal("Engine did not receive archive before browser EOF")
	}
	_, _ = writer.Write([]byte("tail"))
	_ = writer.Close()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
}

func TestDockerExtendedSingleHeavyOperationAndCancellation(t *testing.T) {
	started, canceled := make(chan struct{}), make(chan struct{})
	var calls atomic.Int32
	fixture := newExtendedFixture(t, func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
		if calls.Add(1) == 1 {
			write(w, 200, map[string]any{"status": "Loading"})
			w.(http.Flusher).Flush()
			close(started)
			<-r.Context().Done()
			close(canceled)
			return
		}
		write(w, 200, map[string]any{"stream": "Loaded image: demo:next\n"})
	})
	ctx, cancel := context.WithCancel(context.Background())
	request, _ := http.NewRequestWithContext(ctx, "POST", fixture.url+"/images/load", strings.NewReader("tar"))
	request.Header.Set("Content-Type", "application/x-tar")
	response, err := fixture.client.Do(request)
	if err != nil {
		t.Fatal(err)
	}
	<-started
	if code, raw := fixture.call(t, "POST", "/build", []byte("tar")); code != 429 {
		t.Fatalf("concurrent build accepted %d %s", code, raw)
	}
	cancel()
	_ = response.Body.Close()
	select {
	case <-canceled:
	case <-time.After(2 * time.Second):
		t.Fatal("browser cancellation did not cancel Engine request")
	}
	// Engine observes cancellation before the outer handler necessarily releases
	// the gate. Wait on the actual gate rather than adding a scheduling sleep.
	deadline := time.Now().Add(time.Second)
	for len(fixture.ext.streams) != 0 && time.Now().Before(deadline) {
		time.Sleep(time.Millisecond)
	}
	if code, raw := fixture.call(t, "POST", "/images/load", []byte("tar")); code != 200 || !bytes.Contains(raw, []byte("\"type\":\"complete\"")) || calls.Load() != 2 {
		t.Fatalf("gate was not reusable: %d %s calls=%d", code, raw, calls.Load())
	}
}

func TestDockerExtendedCreatePreservesOptionsAndRetainsFailedStart(t *testing.T) {
	var mu sync.Mutex
	var captured map[string]any
	var endpoints []string
	fixture := newExtendedFixture(t, func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		endpoints = append(endpoints, r.Method+" "+r.URL.String())
		if strings.HasSuffix(r.URL.Path, "/create") {
			decoder := json.NewDecoder(r.Body)
			decoder.UseNumber()
			if err := decoder.Decode(&captured); err != nil {
				t.Error(err)
			}
			write(w, 201, map[string]any{"Id": extendedContainerID, "Warnings": []string{"engine warning"}})
		} else {
			write(w, 500, map[string]any{"message": "port already allocated"})
		}
	})
	config := map[string]any{
		"Image": "demo:local", "Env": []string{"TOKEN=private"}, "Cmd": []string{"server", "--serve"}, "Entrypoint": "",
		"ExposedPorts": map[string]any{"8080/tcp": map[string]any{}},
		"Labels":       map[string]any{"user.label": "keep"},
		"HostConfig": map[string]any{
			"Memory":        json.Number("9223372036854775807"),
			"PortBindings":  map[string]any{"8080/tcp": []any{map[string]any{"HostIp": "127.0.0.1", "HostPort": "18080"}}},
			"Mounts":        []any{map[string]any{"Type": "bind", "Source": "/home/中文", "Target": "/data", "ReadOnly": true}},
			"Ulimits":       []any{map[string]any{"Name": "nofile", "Hard": 2048, "Soft": 1024}},
			"RestartPolicy": map[string]any{"Name": "unless-stopped"},
		},
		"NetworkingConfig":   map[string]any{"EndpointsConfig": map[string]any{"business-net": map[string]any{"Aliases": []string{"service"}}}},
		"FutureEngineOption": map[string]any{"integer": json.Number("9223372036854775807")},
	}
	code, raw := fixture.call(t, "POST", "/containers/create", map[string]any{"name": "business-demo", "start": true, "config": config})
	got := decodeExtended(t, raw)
	if code != 409 || got["created"] != true || got["started"] != false || got["id"] != extendedContainerID || got["startError"] != "port already allocated" {
		t.Fatalf("ambiguous partial create %d %s", code, raw)
	}
	expectedRaw, _ := json.Marshal(config)
	var expected map[string]any
	decoder := json.NewDecoder(bytes.NewReader(expectedRaw))
	decoder.UseNumber()
	_ = decoder.Decode(&expected)
	expected["Labels"].(map[string]any)["io.rock-panel.business"] = "true"
	mu.Lock()
	defer mu.Unlock()
	if !reflect.DeepEqual(captured, expected) {
		t.Fatalf("Engine options lost or changed\ngot=%#v\nwant=%#v", captured, expected)
	}
	if len(endpoints) != 2 || !strings.Contains(endpoints[0], "/containers/create?name=business-demo") || !strings.HasSuffix(endpoints[1], "/"+extendedContainerID+"/start") {
		t.Fatalf("unexpected implicit pull/delete or other mutation: %v", endpoints)
	}
}

func TestDockerExtendedCreateValidatesAndProtectsPanel(t *testing.T) {
	var calls atomic.Int32
	fixture := newExtendedFixture(t, func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		write(w, 500, map[string]any{"message": "validation should not reach Engine"})
	})
	for _, test := range []struct {
		name string
		body map[string]any
	}{
		{"panel name", map[string]any{"name": "rock-panel-web", "config": map[string]any{"Image": "demo"}}},
		{"panel role", map[string]any{"config": map[string]any{"Image": "demo", "Labels": map[string]any{"io.rock-panel.role": "agent"}}}},
		{"case folded role", map[string]any{"config": map[string]any{"image": "demo", "labels": map[string]any{"IO.ROCK-PANEL.ROLE": "web"}}}},
		{"compose panel", map[string]any{"config": map[string]any{"Image": "demo", "Labels": map[string]any{"com.docker.compose.project": "rock-panel"}}}},
		{"name", map[string]any{"name": "../bad", "config": map[string]any{"Image": "demo"}}},
		{"env type", map[string]any{"config": map[string]any{"Image": "demo", "Env": "A=B"}}},
		{"memory string", map[string]any{"config": map[string]any{"Image": "demo", "HostConfig": map[string]any{"Memory": "100"}}}},
		{"memory negative", map[string]any{"config": map[string]any{"Image": "demo", "HostConfig": map[string]any{"Memory": -1}}}},
		{"memory fraction", map[string]any{"config": map[string]any{"Image": "demo", "HostConfig": map[string]any{"Memory": 1.5}}}},
		{"container port", map[string]any{"config": map[string]any{"Image": "demo", "ExposedPorts": map[string]any{"70000/tcp": map[string]any{}}}}},
		{"host port numeric", map[string]any{"config": map[string]any{"Image": "demo", "HostConfig": map[string]any{"PortBindings": map[string]any{"80/tcp": []any{map[string]any{"HostPort": 80}}}}}}},
		{"network type", map[string]any{"config": map[string]any{"Image": "demo", "NetworkingConfig": []any{}}}},
		{"conflicting fields", map[string]any{"config": map[string]any{"Image": "demo", "image": "other"}}},
		{"start type", map[string]any{"start": "true", "config": map[string]any{"Image": "demo"}}},
	} {
		t.Run(test.name, func(t *testing.T) {
			code, raw := fixture.call(t, "POST", "/containers/create", test.body)
			if code < 400 || code >= 500 {
				t.Fatalf("invalid create was accepted %d %s", code, raw)
			}
		})
	}
	if calls.Load() != 0 {
		t.Fatalf("invalid request reached Engine %d times", calls.Load())
	}
}

func TestDockerExtendedCreateMissingImageDoesNotPullAndSuccessStarts(t *testing.T) {
	var calls atomic.Int32
	fixture := newExtendedFixture(t, func(w http.ResponseWriter, r *http.Request) {
		switch calls.Add(1) {
		case 1:
			write(w, 404, map[string]any{"message": "No such image: missing"})
		case 2:
			write(w, 201, map[string]any{"Id": extendedContainerID})
		case 3:
			if !strings.HasSuffix(r.URL.Path, "/start") {
				t.Errorf("unexpected call %s", r.URL)
			}
			w.WriteHeader(204)
		default:
			t.Errorf("unexpected implicit operation %s", r.URL)
		}
	})
	body := map[string]any{"start": true, "config": map[string]any{"Image": "missing"}}
	if code, raw := fixture.call(t, "POST", "/containers/create", body); code != 404 || !bytes.Contains(raw, []byte("No such image")) {
		t.Fatalf("missing image %d %s", code, raw)
	}
	if calls.Load() != 1 {
		t.Fatal("missing image triggered implicit pull")
	}
	if code, raw := fixture.call(t, "POST", "/containers/create", body); code != 201 || decodeExtended(t, raw)["started"] != true || calls.Load() != 3 {
		t.Fatalf("create/start failed %d %s", code, raw)
	}
}

func TestDockerExtendedInspectRedactsEnvAndChoices(t *testing.T) {
	fixture := newExtendedFixture(t, func(w http.ResponseWriter, r *http.Request) {
		switch {
		case strings.HasSuffix(r.URL.Path, "/json"):
			write(w, 200, map[string]any{
				"Id": extendedContainerID, "Name": "/rock-panel-web", "Image": "sha256:image",
				"Config":          map[string]any{"Image": "demo", "Env": []string{"TOKEN=do-not-show", "LANG=C"}, "Labels": map[string]any{"app.secret": "hide-label", "safe": "visible"}},
				"HostConfig":      map[string]any{"LogConfig": map[string]any{"Config": map[string]any{"password": "hide-password"}}},
				"State":           map[string]any{"Status": "running", "Health": map[string]any{"Status": "healthy", "Log": []any{map[string]any{"Output": "do-not-show"}}}},
				"NetworkSettings": map[string]any{"Networks": map[string]any{"bridge": map[string]any{"Aliases": []string{"demo"}, "IPAddress": "172.17.0.2"}}},
			})
		case strings.HasSuffix(r.URL.Path, "/networks"):
			write(w, 200, []any{map[string]any{"Id": "net-id", "Name": "bridge", "Driver": "bridge", "Internal": false}})
		case strings.HasSuffix(r.URL.Path, "/volumes"):
			write(w, 200, map[string]any{"Volumes": []any{map[string]any{"Name": "data", "Driver": "local", "Options": map[string]any{"o": "password=do-not-show"}, "Labels": map[string]any{"token": "hide-token"}}}})
		default:
			t.Errorf("unexpected endpoint %s", r.URL)
		}
	})
	code, raw := fixture.call(t, "GET", "/containers/"+extendedContainerID+"/inspect", nil)
	inspect := decodeExtended(t, raw)
	config, _ := inspect["config"].(map[string]any)
	if code != 200 || inspect["envRedacted"] != true || inspect["protected"] != true || !reflect.DeepEqual(inspect["envKeys"], []any{"LANG", "TOKEN"}) || !reflect.DeepEqual(config["Env"], []any{}) {
		t.Fatalf("unsafe/unusable inspect %d %s", code, raw)
	}
	for _, sensitive := range []string{"do-not-show", "hide-label", "hide-password"} {
		if bytes.Contains(raw, []byte(sensitive)) {
			t.Fatalf("inspect leaked %s", sensitive)
		}
	}
	for _, endpoint := range []string{"/networks", "/volumes"} {
		code, raw := fixture.call(t, "GET", endpoint, nil)
		items, _ := decodeExtended(t, raw)["items"].([]any)
		if code != 200 || len(items) != 1 || bytes.Contains(raw, []byte("do-not-show")) || bytes.Contains(raw, []byte("hide-token")) {
			t.Fatalf("unsafe choices %s %d %s", endpoint, code, raw)
		}
	}
}

func TestDockerExtendedRejectsInvalidBuildAndMedia(t *testing.T) {
	var calls atomic.Int32
	fixture := newExtendedFixture(t, func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		w.WriteHeader(500)
	})
	for _, query := range []string{"dockerfile=../Dockerfile", "dockerfile=/Dockerfile", "pull=maybe", "buildargs=%7B%22N%22%3A1%7D", "remote=https://example.com", "tag=a&tag=b"} {
		code, raw := fixture.call(t, "POST", "/build?"+query, []byte("tar"))
		if code != 400 {
			t.Fatalf("query %q accepted %d %s", query, code, raw)
		}
	}
	if code, raw := fixture.call(t, "POST", "/images/load", map[string]any{"data": "tar"}); code != 415 {
		t.Fatalf("JSON archive accepted %d %s", code, raw)
	}
	if code, raw := fixture.call(t, "POST", "/images/load", []byte{}); code != 413 {
		t.Fatalf("empty archive accepted %d %s", code, raw)
	}
	if calls.Load() != 0 {
		t.Fatalf("invalid request reached Engine %d times", calls.Load())
	}
}

func TestDockerExtendedStreamingHTTPError(t *testing.T) {
	fixture := newExtendedFixture(t, func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
		write(w, 500, map[string]any{"message": "daemon unavailable"})
	})
	code, raw := fixture.call(t, "POST", "/images/load", []byte("tar"))
	if code != 500 || fmt.Sprint(decodeExtended(t, raw)["error"]) != "daemon unavailable" {
		t.Fatalf("Engine error lost %d %s", code, raw)
	}
}
