package manage

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net"
	"net/http"
	"net/url"
	"path"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
)

const (
	maxDockerArchiveBytes   int64 = 64 << 30
	maxDockerProgressRecord       = 1 << 20
	maxDockerJSONResponse         = 4 << 20
)

// Source: Docker's versioned Engine OpenAPI specification: /images/load,
// /build, /containers/create, /containers/{id}/json, /networks and /volumes.
// A Docker HTTP 200 progress stream can contain errorDetail; only our explicit
// terminal complete frame denotes a successful operation.
type dockerExtended struct {
	service *Service
	streams chan struct{}
	client  *http.Client
}

func (s *Service) registerDockerExtended(mux *http.ServeMux) {
	extended := newDockerExtended(s)
	mux.HandleFunc("POST /api/v1/docker/images/load", extended.load)
	mux.HandleFunc("POST /api/v1/docker/build", extended.build)
	mux.HandleFunc("POST /api/v1/docker/containers/create", extended.create)
	mux.HandleFunc("GET /api/v1/docker/containers/{id}/inspect", extended.inspect)
	mux.HandleFunc("POST /api/v1/docker/containers/{id}/inspect", extended.inspect)
	mux.HandleFunc("GET /api/v1/docker/containers/{id}", extended.inspect)
	mux.HandleFunc("GET /api/v1/docker/networks", extended.networks)
	mux.HandleFunc("GET /api/v1/docker/volumes", extended.volumes)
}

// The long-stream client shares Engine addressing but not the ordinary
// client's total 15-second timeout. All I/O renews a ten-minute idle deadline.
// Cancellation of the browser request cancels the Engine request as well.
func newDockerExtended(s *Service) *dockerExtended {
	client := *s.docker
	client.Timeout = 0
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	if transport, ok := s.docker.Transport.(*http.Transport); ok {
		clone := transport.Clone()
		dial := clone.DialContext
		if dial == nil {
			dial = (&net.Dialer{Timeout: 5 * time.Second}).DialContext
		}
		clone.DialContext = func(ctx context.Context, network, address string) (net.Conn, error) {
			conn, err := dial(ctx, network, address)
			if err != nil {
				return nil, err
			}
			_ = conn.SetDeadline(time.Now().Add(10 * time.Minute))
			return &dockerStreamConn{Conn: conn}, nil
		}
		clone.ResponseHeaderTimeout = 2 * time.Minute
		clone.IdleConnTimeout = 30 * time.Second
		clone.MaxIdleConnsPerHost = 2
		client.Transport = clone
	}
	return &dockerExtended{service: s, streams: make(chan struct{}, 1), client: &client}
}

type dockerStreamConn struct{ net.Conn }

func (c *dockerStreamConn) Read(p []byte) (int, error) {
	_ = c.Conn.SetDeadline(time.Now().Add(10 * time.Minute))
	return c.Conn.Read(p)
}
func (c *dockerStreamConn) Write(p []byte) (int, error) {
	_ = c.Conn.SetDeadline(time.Now().Add(10 * time.Minute))
	return c.Conn.Write(p)
}

// The outbound connection's deadline cannot limit a stalled browser upload:
// the transport may be waiting for its next request-body read before writing.
// Bound that idle wait on the incoming connection as well.
type dockerUploadBody struct {
	io.Reader
	controller *http.ResponseController
}

func (body dockerUploadBody) Read(buffer []byte) (int, error) {
	_ = body.controller.SetReadDeadline(time.Now().Add(10 * time.Minute))
	return body.Reader.Read(buffer)
}

func extendedError(w http.ResponseWriter, status int, message string) {
	write(w, status, map[string]any{"ok": false, "error": message})
}

func (e *dockerExtended) engine(ctx context.Context, client *http.Client, method, endpoint string, body io.Reader, contentType string, length int64) (*http.Response, error) {
	e.service.negotiate(ctx)
	req, err := http.NewRequestWithContext(ctx, method, "http://docker/"+e.service.version+endpoint, body)
	if err != nil {
		return nil, err
	}
	req.ContentLength = length
	if contentType != "" {
		req.Header.Set("Content-Type", contentType)
	}
	return client.Do(req)
}

func dockerResponseMessage(response *http.Response) string {
	raw, err := io.ReadAll(io.LimitReader(response.Body, 65537))
	if err != nil || len(raw) > 65536 {
		return "Docker 错误响应超过上限或不可读"
	}
	var message map[string]any
	if json.Unmarshal(raw, &message) == nil {
		if value, ok := message["message"].(string); ok && value != "" {
			return value
		}
		if value := dockerEventError(message); value != "" {
			return value
		}
	}
	return "Docker 返回 " + response.Status
}

func engineFailureStatus(code int) int {
	if code >= 400 && code <= 599 {
		return code
	}
	return http.StatusBadGateway
}

func (e *dockerExtended) load(w http.ResponseWriter, r *http.Request) {
	e.stream(w, r, "load", "/images/load?quiet=false")
}

func (e *dockerExtended) build(w http.ResponseWriter, r *http.Request) {
	query, err := dockerBuildQuery(r.URL.Query())
	if err != nil {
		extendedError(w, 400, err.Error())
		return
	}
	e.stream(w, r, "build", "/build?"+query.Encode())
}

func dockerBuildQuery(input url.Values) (url.Values, error) {
	out := url.Values{"rm": {"true"}, "forcerm": {"true"}}
	allowed := map[string]bool{"tag": true, "dockerfile": true, "pull": true, "nocache": true, "target": true, "buildargs": true}
	for key, values := range input {
		if !allowed[key] || len(values) != 1 {
			return nil, fmt.Errorf("不支持或重复的构建参数：%s", key)
		}
		value := values[0]
		if strings.ContainsRune(value, 0) || len(value) > 32768 {
			return nil, errors.New("构建参数过长或包含非法字符")
		}
		switch key {
		case "tag":
			if value != "" {
				if !imageName.MatchString(value) {
					return nil, errors.New("镜像标签无效")
				}
				out.Set("t", value)
			}
		case "dockerfile":
			if value == "" {
				value = "Dockerfile"
			}
			if path.IsAbs(value) || strings.Contains(value, "\\") {
				return nil, errors.New("Dockerfile 必须位于上传的构建上下文中")
			}
			for _, part := range strings.Split(value, "/") {
				if part == ".." {
					return nil, errors.New("Dockerfile 路径不能包含 ..")
				}
			}
			out.Set(key, value)
		case "pull", "nocache":
			boolean, err := strconv.ParseBool(value)
			if err != nil {
				return nil, fmt.Errorf("%s 必须为布尔值", key)
			}
			out.Set(key, strconv.FormatBool(boolean))
		case "target":
			if value != "" && !dockerContainerName.MatchString(value) {
				return nil, errors.New("构建目标阶段名称无效")
			}
			if value != "" {
				out.Set(key, value)
			}
		case "buildargs":
			var arguments map[string]any
			if err := json.Unmarshal([]byte(value), &arguments); err != nil || arguments == nil {
				return nil, errors.New("buildargs 必须为 JSON 字符串映射")
			}
			for name, argument := range arguments {
				if name == "" {
					return nil, errors.New("构建参数名称不能为空")
				}
				if _, ok := argument.(string); !ok && argument != nil {
					return nil, errors.New("构建参数值必须为字符串或 null")
				}
			}
			out.Set(key, value)
		}
	}
	return out, nil
}

func (e *dockerExtended) stream(w http.ResponseWriter, r *http.Request, operation, endpoint string) {
	select {
	case e.streams <- struct{}{}:
		defer func() { <-e.streams }()
	default:
		w.Header().Set("Retry-After", "5")
		extendedError(w, 429, "已有镜像导入或构建任务，请等待完成后重试")
		return
	}
	mediaType, _, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil || (mediaType != "application/x-tar" && mediaType != "application/octet-stream" && mediaType != "application/gzip" && mediaType != "application/x-gzip") {
		extendedError(w, 415, "请发送 TAR 构建上下文或镜像归档原始数据")
		return
	}
	if r.ContentLength == 0 || r.ContentLength > maxDockerArchiveBytes {
		extendedError(w, 413, "归档不能为空，且不能超过 64 GiB")
		return
	}
	controller := http.NewResponseController(w)
	_ = controller.EnableFullDuplex()
	defer controller.SetWriteDeadline(time.Time{})
	defer controller.SetReadDeadline(time.Time{})
	body := http.MaxBytesReader(w, r.Body, maxDockerArchiveBytes)
	defer body.Close()
	response, err := e.engine(r.Context(), e.client, http.MethodPost, endpoint, dockerUploadBody{Reader: body, controller: controller}, mediaType, r.ContentLength)
	if err != nil {
		extendedError(w, 502, "Docker 请求中断或服务不可用")
		return
	}
	defer response.Body.Close()
	if response.StatusCode >= 300 {
		extendedError(w, engineFailureStatus(response.StatusCode), dockerResponseMessage(response))
		return
	}
	reader := bufio.NewReaderSize(response.Body, 64<<10)
	written, received, confirmed := false, false, false
	encoder := json.NewEncoder(w)
	begin := func() {
		if !written {
			w.Header().Set("Content-Type", "application/x-ndjson; charset=utf-8")
			w.Header().Set("Cache-Control", "no-store")
			w.Header().Set("X-Content-Type-Options", "nosniff")
			w.Header().Set("Trailer", "X-Rock-Panel-Stream-Status")
			w.WriteHeader(200)
			written = true
		}
	}
	send := func(frame any) error {
		begin()
		_ = controller.SetWriteDeadline(time.Now().Add(30 * time.Second))
		if err := encoder.Encode(frame); err != nil {
			return err
		}
		return controller.Flush()
	}
	failure := func(message string) {
		if !written {
			extendedError(w, 502, message)
			return
		}
		w.Header().Set("X-Rock-Panel-Stream-Status", "error")
		_ = send(map[string]any{"type": "error", "ok": false, "operation": operation, "error": message})
	}
	for {
		record, readErr := dockerProgressRecord(reader)
		if len(record) > 0 {
			var event map[string]any
			if err := json.Unmarshal(record, &event); err != nil || event == nil {
				failure("Docker 返回了无效的进度数据")
				return
			}
			if message := dockerEventError(event); message != "" {
				failure(message)
				return
			}
			received = true
			confirmed = confirmed || dockerEventComplete(operation, event)
			if err := send(map[string]any{"type": "progress", "operation": operation, "event": event}); err != nil {
				return
			}
		}
		if readErr == io.EOF {
			if !received || !confirmed {
				failure("Docker 进度流结束但未返回成功结果，不能确认操作完成")
				return
			}
			w.Header().Set("X-Rock-Panel-Stream-Status", "complete")
			_ = send(map[string]any{"type": "complete", "ok": true, "operation": operation})
			return
		}
		if readErr != nil {
			failure("Docker 进度流中断或单条输出超过 1 MiB")
			return
		}
	}
}

func dockerProgressRecord(reader *bufio.Reader) ([]byte, error) {
	var record []byte
	for {
		part, err := reader.ReadSlice('\n')
		if len(record)+len(part) > maxDockerProgressRecord {
			return nil, errors.New("oversized Docker progress record")
		}
		record = append(record, part...)
		if err != bufio.ErrBufferFull {
			return bytes.TrimSpace(record), err
		}
	}
}

func dockerEventError(event map[string]any) string {
	if detail, ok := event["errorDetail"].(map[string]any); ok {
		if message, ok := detail["message"].(string); ok && message != "" {
			return message
		}
		if message, ok := event["error"].(string); ok && message != "" {
			return message
		}
		return "Docker 返回了错误结果但未提供错误说明"
	}
	if message, ok := event["error"].(string); ok {
		return message
	}
	return ""
}

func dockerEventComplete(operation string, event map[string]any) bool {
	if operation == "build" {
		if auxiliary, ok := event["aux"].(map[string]any); ok {
			if id, ok := auxiliary["ID"].(string); ok && id != "" {
				return true
			}
		}
	}
	stream, _ := event["stream"].(string)
	for _, line := range strings.Split(stream, "\n") {
		if operation == "load" && (strings.HasPrefix(line, "Loaded image: ") || strings.HasPrefix(line, "Loaded image ID: ")) {
			return true
		}
		if operation == "build" && (strings.HasPrefix(line, "Successfully built ") || strings.HasPrefix(line, "Successfully tagged ")) {
			return true
		}
	}
	return false
}

var dockerContainerName = regexp.MustCompile("^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")

func protectedPanelName(name string) bool {
	name = strings.ToLower(strings.TrimPrefix(name, "/"))
	return name == "rock-panel" || strings.HasPrefix(name, "rock-panel-")
}

func canonicalDockerKeys(object map[string]any, known ...string) error {
	found := map[string]string{}
	for key := range object {
		folded := strings.ToLower(key)
		if previous, ok := found[folded]; ok {
			return fmt.Errorf("重复或大小写冲突的配置字段：%s / %s", previous, key)
		}
		found[folded] = key
	}
	for _, canonical := range known {
		if original, ok := found[strings.ToLower(canonical)]; ok && original != canonical {
			object[canonical] = object[original]
			delete(object, original)
		}
	}
	return nil
}

func dockerObject(parent map[string]any, key string) (map[string]any, error) {
	value, exists := parent[key]
	if !exists || value == nil {
		return nil, nil
	}
	object, ok := value.(map[string]any)
	if !ok {
		return nil, fmt.Errorf("%s 必须为 JSON 对象", key)
	}
	return object, nil
}

func dockerStrings(parent map[string]any, keys ...string) error {
	for _, key := range keys {
		if value, exists := parent[key]; exists && value != nil {
			text, ok := value.(string)
			if !ok || strings.ContainsRune(text, 0) {
				return fmt.Errorf("%s 必须为合法字符串", key)
			}
		}
	}
	return nil
}

func dockerStringArrays(parent map[string]any, keys ...string) error {
	for _, key := range keys {
		if value, exists := parent[key]; exists && value != nil {
			items, ok := value.([]any)
			if !ok {
				return fmt.Errorf("%s 必须为字符串数组", key)
			}
			for _, value := range items {
				text, ok := value.(string)
				if !ok || strings.ContainsRune(text, 0) {
					return fmt.Errorf("%s 含有无效的字符串元素", key)
				}
			}
		}
	}
	return nil
}

func dockerCommands(parent map[string]any, keys ...string) error {
	for _, key := range keys {
		if text, ok := parent[key].(string); ok {
			if strings.ContainsRune(text, 0) {
				return fmt.Errorf("%s 含有非法字符", key)
			}
			continue
		}
		if err := dockerStringArrays(parent, key); err != nil {
			return err
		}
	}
	return nil
}

func dockerBooleans(parent map[string]any, keys ...string) error {
	for _, key := range keys {
		if value, exists := parent[key]; exists && value != nil {
			if _, ok := value.(bool); !ok {
				return fmt.Errorf("%s 必须为布尔值", key)
			}
		}
	}
	return nil
}

func dockerPort(text string) bool {
	parts := strings.Split(text, "/")
	if len(parts) > 2 {
		return false
	}
	port, err := strconv.Atoi(parts[0])
	if err != nil || port < 1 || port > 65535 {
		return false
	}
	return len(parts) == 1 || parts[1] == "tcp" || parts[1] == "udp" || parts[1] == "sctp"
}

func dockerHostPort(text string) bool {
	if text == "" || text == "0" {
		return true
	}
	parts := strings.Split(text, "-")
	if len(parts) > 2 {
		return false
	}
	start, err := strconv.Atoi(parts[0])
	if err != nil || start < 1 || start > 65535 {
		return false
	}
	if len(parts) == 2 {
		end, err := strconv.Atoi(parts[1])
		return err == nil && end >= start && end <= 65535
	}
	return true
}

func validateDockerConfig(config map[string]any) error {
	if err := canonicalDockerKeys(config, "Image", "Env", "Cmd", "Entrypoint", "Labels", "HostConfig", "NetworkingConfig", "ExposedPorts", "Volumes"); err != nil {
		return err
	}
	image, ok := config["Image"].(string)
	if !ok || !imageName.MatchString(image) {
		return errors.New("config.Image 必须为有效的镜像名称或本地镜像 ID")
	}
	if err := dockerStrings(config, "Hostname", "Domainname", "User", "WorkingDir", "StopSignal", "MacAddress"); err != nil {
		return err
	}
	if err := dockerStringArrays(config, "Env"); err != nil {
		return err
	}
	if err := dockerCommands(config, "Cmd", "Entrypoint", "Shell"); err != nil {
		return err
	}
	if err := dockerBooleans(config, "Tty", "OpenStdin", "StdinOnce", "AttachStdin", "AttachStdout", "AttachStderr", "NetworkDisabled"); err != nil {
		return err
	}
	labels, err := dockerObject(config, "Labels")
	if err != nil {
		return err
	}
	if labels == nil {
		labels = map[string]any{}
	}
	for key, value := range labels {
		if strings.EqualFold(key, "io.rock-panel.role") {
			return errors.New("不能冒用面板自身的受保护角色标签")
		}
		if strings.EqualFold(key, "com.docker.compose.project") && value == "rock-panel" {
			return errors.New("不能加入面板自身的 Compose 项目")
		}
		if _, ok := value.(string); !ok {
			return errors.New("Labels 的值必须为字符串")
		}
	}
	labels["io.rock-panel.business"] = "true"
	config["Labels"] = labels
	for _, key := range []string{"ExposedPorts", "Volumes"} {
		values, err := dockerObject(config, key)
		if err != nil {
			return err
		}
		for name, value := range values {
			if key == "ExposedPorts" && !dockerPort(name) {
				return errors.New("ExposedPorts 的端口或协议无效")
			}
			if _, ok := value.(map[string]any); !ok && value != nil {
				return fmt.Errorf("%s 的值必须为对象", key)
			}
		}
	}
	host, err := dockerObject(config, "HostConfig")
	if err != nil {
		return err
	}
	if host != nil {
		known := []string{"Memory", "MemoryReservation", "MemorySwap", "MemorySwappiness", "NanoCpus", "CpuShares", "CpuPeriod", "CpuQuota", "PidsLimit", "OomScoreAdj", "ShmSize", "PortBindings", "NetworkMode", "Privileged", "ReadonlyRootfs", "PublishAllPorts", "AutoRemove", "Init", "Binds", "CapAdd", "CapDrop", "SecurityOpt", "Dns", "DnsOptions", "DnsSearch", "ExtraHosts", "GroupAdd", "VolumesFrom"}
		if err := canonicalDockerKeys(host, known...); err != nil {
			return err
		}
		for _, key := range []string{"Memory", "MemoryReservation", "MemorySwap", "MemorySwappiness", "NanoCpus", "CpuShares", "CpuPeriod", "CpuQuota", "PidsLimit", "OomScoreAdj", "ShmSize"} {
			if value, exists := host[key]; exists && value != nil {
				number, ok := value.(json.Number)
				if !ok {
					return fmt.Errorf("%s 必须为整数", key)
				}
				n, err := number.Int64()
				minimum := int64(0)
				if key == "MemorySwap" || key == "CpuQuota" || key == "PidsLimit" {
					minimum = -1
				}
				if key == "OomScoreAdj" {
					minimum = -1000
				}
				if err != nil || n < minimum || key == "MemorySwappiness" && n > 100 || key == "OomScoreAdj" && n > 1000 {
					return fmt.Errorf("%s 数值超出允许范围", key)
				}
			}
		}
		if err := dockerStrings(host, "NetworkMode", "PidMode", "IpcMode", "UTSMode", "UsernsMode", "CgroupnsMode", "Runtime"); err != nil {
			return err
		}
		if err := dockerStringArrays(host, "Binds", "CapAdd", "CapDrop", "SecurityOpt", "Dns", "DnsOptions", "DnsSearch", "ExtraHosts", "GroupAdd", "VolumesFrom"); err != nil {
			return err
		}
		if err := dockerBooleans(host, "Privileged", "ReadonlyRootfs", "PublishAllPorts", "AutoRemove", "Init", "OomKillDisable"); err != nil {
			return err
		}
		bindings, err := dockerObject(host, "PortBindings")
		if err != nil {
			return err
		}
		for port, value := range bindings {
			if !dockerPort(port) {
				return errors.New("PortBindings 的容器端口无效")
			}
			entries, ok := value.([]any)
			if value == nil {
				continue
			}
			if !ok {
				return errors.New("PortBindings 每个端口必须为绑定数组")
			}
			for _, value := range entries {
				binding, ok := value.(map[string]any)
				if !ok {
					return errors.New("端口绑定必须为对象")
				}
				if err := canonicalDockerKeys(binding, "HostIp", "HostPort"); err != nil {
					return err
				}
				if err := dockerStrings(binding, "HostIp", "HostPort"); err != nil {
					return err
				}
				if ip, ok := binding["HostIp"].(string); ok && ip != "" && net.ParseIP(ip) == nil {
					return errors.New("HostIp 必须为有效的 IP 地址")
				}
				if value, exists := binding["HostPort"]; exists {
					port, ok := value.(string)
					if !ok || !dockerHostPort(port) {
						return errors.New("HostPort 必须为端口字符串或合法端口范围")
					}
				}
			}
		}
	}
	networking, err := dockerObject(config, "NetworkingConfig")
	if err != nil {
		return err
	}
	if networking != nil {
		if err := canonicalDockerKeys(networking, "EndpointsConfig"); err != nil {
			return err
		}
		endpoints, err := dockerObject(networking, "EndpointsConfig")
		if err != nil {
			return err
		}
		for name, value := range endpoints {
			if name == "" {
				return errors.New("网络名称不能为空")
			}
			if _, ok := value.(map[string]any); !ok && value != nil {
				return errors.New("EndpointsConfig 的网络参数必须为对象")
			}
		}
	}
	return nil
}

func (e *dockerExtended) create(w http.ResponseWriter, r *http.Request) {
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20))
	decoder.UseNumber()
	var input map[string]any
	if err := decoder.Decode(&input); err != nil || input == nil {
		extendedError(w, 400, "创建请求必须为 JSON 对象")
		return
	}
	var extra any
	if decoder.Decode(&extra) != io.EOF {
		extendedError(w, 400, "创建请求含有额外或过长的 JSON 内容")
		return
	}
	name := ""
	if value, exists := input["name"]; exists {
		var ok bool
		name, ok = value.(string)
		if !ok || name != "" && !dockerContainerName.MatchString(name) {
			extendedError(w, 400, "容器名称无效")
			return
		}
	}
	if protectedPanelName(name) {
		extendedError(w, 403, "不能冒用面板自身容器名称")
		return
	}
	start := false
	if value, exists := input["start"]; exists {
		var ok bool
		start, ok = value.(bool)
		if !ok {
			extendedError(w, 400, "start 必须为布尔值")
			return
		}
	}
	config, err := dockerObject(input, "config")
	if err != nil || config == nil {
		extendedError(w, 400, "config 必须为标准 Docker Engine 创建配置对象")
		return
	}
	if err := validateDockerConfig(config); err != nil {
		extendedError(w, 400, err.Error())
		return
	}
	body, err := json.Marshal(config)
	if err != nil {
		extendedError(w, 400, "配置无法编码")
		return
	}
	endpoint := "/containers/create"
	if name != "" {
		endpoint += "?name=" + url.QueryEscape(name)
	}
	response, err := e.engine(r.Context(), e.service.docker, "POST", endpoint, bytes.NewReader(body), "application/json", int64(len(body)))
	if err != nil {
		extendedError(w, 502, "Docker 创建请求中断")
		return
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusCreated {
		extendedError(w, engineFailureStatus(response.StatusCode), dockerResponseMessage(response))
		return
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, 65537))
	var created map[string]any
	if err != nil || len(raw) > 65536 || json.Unmarshal(raw, &created) != nil {
		extendedError(w, 502, "Docker 返回的创建结果无效，请刷新容器列表确认")
		return
	}
	id, ok := created["Id"].(string)
	if !ok || !dockerID.MatchString(id) {
		extendedError(w, 502, "Docker 返回的容器 ID 无效，请刷新容器列表确认")
		return
	}
	e.service.mu.Lock()
	e.service.cacheAt = time.Time{}
	e.service.mu.Unlock()
	warnings := created["Warnings"]
	if warnings == nil {
		warnings = []any{}
	}
	result := map[string]any{"ok": true, "id": id, "name": name, "created": true, "started": false, "warnings": warnings}
	if start {
		response, err := e.engine(r.Context(), e.service.docker, "POST", "/containers/"+id+"/start", nil, "", 0)
		if err != nil {
			result["ok"], result["error"], result["startError"] = false, "容器已创建但启动请求中断；对象已保留，请刷新列表确认状态", "启动请求中断"
			write(w, 409, result)
			return
		}
		defer response.Body.Close()
		if response.StatusCode != 204 && response.StatusCode != 304 {
			message := dockerResponseMessage(response)
			result["ok"] = false
			result["error"] = "容器已创建但启动失败；对象已保留：" + message
			result["startError"] = message
			write(w, 409, result)
			return
		}
		result["started"] = true
	}
	write(w, 201, result)
}

func (e *dockerExtended) readJSON(r *http.Request, endpoint string, destination any) error {
	response, err := e.engine(r.Context(), e.service.docker, "GET", endpoint, nil, "", 0)
	if err != nil {
		return errors.New("Docker 服务不可用")
	}
	defer response.Body.Close()
	if response.StatusCode >= 300 {
		return errors.New(dockerResponseMessage(response))
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, maxDockerJSONResponse+1))
	if err != nil || len(raw) > maxDockerJSONResponse {
		return errors.New("Docker 返回的配置数据超过 4 MiB 上限或不可读")
	}
	return json.Unmarshal(raw, destination)
}

func pickDockerFields(input map[string]any, fields ...string) map[string]any {
	output := map[string]any{}
	for _, field := range fields {
		if value, exists := input[field]; exists {
			output[field] = value
		}
	}
	return output
}

func redactDockerValues(value any) any {
	switch object := value.(type) {
	case map[string]any:
		for key, child := range object {
			folded := strings.ToLower(key)
			if strings.Contains(folded, "password") || strings.Contains(folded, "secret") || strings.Contains(folded, "token") || strings.Contains(folded, "credential") || strings.Contains(folded, "apikey") {
				object[key] = "[redacted]"
			} else {
				object[key] = redactDockerValues(child)
			}
		}
	case []any:
		for index, child := range object {
			object[index] = redactDockerValues(child)
		}
	}
	return value
}

func (e *dockerExtended) inspect(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if !dockerID.MatchString(id) {
		extendedError(w, 400, "容器 ID 无效")
		return
	}
	var detail map[string]any
	if err := e.readJSON(r, "/containers/"+id+"/json", &detail); err != nil {
		extendedError(w, 502, err.Error())
		return
	}
	source, _ := detail["Config"].(map[string]any)
	config := pickDockerFields(source, "Image", "Hostname", "Domainname", "User", "WorkingDir", "Cmd", "Entrypoint", "ExposedPorts", "Volumes", "Tty", "OpenStdin", "StdinOnce", "NetworkDisabled", "StopSignal", "StopTimeout", "Healthcheck", "Shell", "Labels")
	envKeys := []string{}
	if values, ok := source["Env"].([]any); ok {
		for _, value := range values {
			if text, ok := value.(string); ok {
				envKeys = append(envKeys, strings.SplitN(text, "=", 2)[0])
			}
		}
	}
	sort.Strings(envKeys)
	config["Env"] = []string{}
	config["HostConfig"] = detail["HostConfig"]
	networks, _ := object(detail, "NetworkSettings")["Networks"].(map[string]any)
	endpoints := map[string]any{}
	for name, value := range networks {
		if network, ok := value.(map[string]any); ok {
			endpoints[name] = pickDockerFields(network, "IPAMConfig", "Links", "Aliases", "DriverOpts", "MacAddress", "GwPriority")
		}
	}
	config["NetworkingConfig"] = map[string]any{"EndpointsConfig": endpoints}
	config = redactDockerValues(config).(map[string]any)
	name, _ := detail["Name"].(string)
	labels, _ := source["Labels"].(map[string]any)
	protected := protectedPanelName(name)
	if role, _ := labels["io.rock-panel.role"].(string); role != "" {
		protected = true
	}
	state := pickDockerFields(object(detail, "State"), "Status", "Running", "Paused", "Restarting", "OOMKilled", "Dead", "Pid", "ExitCode", "StartedAt", "FinishedAt")
	if health, ok := object(detail, "State")["Health"].(map[string]any); ok {
		state["Health"] = pickDockerFields(health, "Status", "FailingStreak")
	}
	write(w, 200, map[string]any{"id": detail["Id"], "name": strings.TrimPrefix(name, "/"), "image": detail["Image"], "created": detail["Created"],
		"state": state, "config": config, "envKeys": envKeys, "envRedacted": true,
		"mounts": detail["Mounts"], "networks": redactDockerValues(networks), "protected": protected,
		"warnings": []string{"环境变量值已省略，敏感配置键已脱敏；复制配置创建新容器时，请重新填写这些值。"}})
}

func (e *dockerExtended) networks(w http.ResponseWriter, r *http.Request) {
	var raw []map[string]any
	if err := e.readJSON(r, "/networks", &raw); err != nil {
		extendedError(w, 502, err.Error())
		return
	}
	items := make([]any, 0, len(raw))
	for _, item := range raw {
		items = append(items, map[string]any{"id": item["Id"], "name": item["Name"], "driver": item["Driver"], "scope": item["Scope"],
			"internal": item["Internal"], "attachable": item["Attachable"], "ipam": item["IPAM"]})
	}
	write(w, 200, map[string]any{"items": items})
}

func (e *dockerExtended) volumes(w http.ResponseWriter, r *http.Request) {
	var raw map[string]any
	if err := e.readJSON(r, "/volumes", &raw); err != nil {
		extendedError(w, 502, err.Error())
		return
	}
	items := []any{}
	if volumes, ok := raw["Volumes"].([]any); ok {
		for _, value := range volumes {
			if item, ok := value.(map[string]any); ok {
				items = append(items, map[string]any{"name": item["Name"], "driver": item["Driver"], "mountpoint": item["Mountpoint"], "scope": item["Scope"], "labels": redactDockerValues(item["Labels"])})
			}
		}
	}
	write(w, 200, map[string]any{"items": items, "warnings": raw["Warnings"]})
}
