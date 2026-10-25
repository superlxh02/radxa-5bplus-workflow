#!/bin/sh
# Root bootstrap; stage a verified Linux ARM64 binary and GEO files beforehand.
set -eu
test "$(id -u)" = 0 || { printf '需要 root\n' >&2; exit 1; }
test "$(uname -s)" = Linux && test "$(uname -m)" = aarch64
/usr/bin/python3 -I -c 'import yaml'
stage=${1:?提供准备目录，包含 mihomo、agent.py、service 和 GEO 文件}
test -f "$stage/mihomo"
test -f "$stage/agent.py"
test -f "$stage/rk5b-mihomo.service"
backup=$(mktemp -d /root/rk5b-mihomo-install.XXXXXX)
for item in /etc/systemd/system/rk5b-mihomo.service /usr/local/libexec/rk5b-clash-agent.py /usr/local/sbin/rk5b-clash-agent /etc/sudoers.d/90-rk5b-clash-agent; do
    if [ -e "$item" ]; then cp -p "$item" "$backup/$(basename "$item")"; fi
done
install -d -m 700 /data/mihomo
install -d -m 755 /usr/local/libexec /usr/local/sbin
install -m 755 "$stage/mihomo" /usr/local/bin/mihomo
install -m 644 "$stage/agent.py" /usr/local/libexec/rk5b-clash-agent.py
for file in Country.mmdb geoip.dat geosite.dat; do
    if [ -f "$stage/$file" ]; then install -m 600 "$stage/$file" "/data/mihomo/$file"; fi
done
cat > /usr/local/sbin/rk5b-clash-agent <<'EOF'
#!/bin/sh
exec /usr/bin/python3 -I /usr/local/libexec/rk5b-clash-agent.py "$@"
EOF
chmod 755 /usr/local/sbin/rk5b-clash-agent
printf 'dev-lxh ALL=(root) NOPASSWD: /usr/local/sbin/rk5b-clash-agent\n' > "$backup/sudoers.new"
visudo -cf "$backup/sudoers.new"
install -m 440 "$backup/sudoers.new" /etc/sudoers.d/90-rk5b-clash-agent
install -m 644 "$stage/rk5b-mihomo.service" /etc/systemd/system/rk5b-mihomo.service
systemctl daemon-reload
# Arch zsh non-login shells do not read /etc/profile.d; cover future SSH/VS Code shells.
if ! test -f /etc/zsh/zshenv || ! grep -Fq '# rk5b-clash managed shell hook' /etc/zsh/zshenv; then
    if test -f /etc/zsh/zshenv; then cp -p /etc/zsh/zshenv "$backup/zshenv.before"; fi
    cat >> /etc/zsh/zshenv <<'EOF'

# rk5b-clash managed shell hook
if [ "${UID:-}" = 1000 ] && [ -r /etc/profile.d/rk5b-clash-proxy.sh ]; then
    . /etc/profile.d/rk5b-clash-proxy.sh
fi
EOF
    chmod 644 /etc/zsh/zshenv
fi
/usr/local/bin/mihomo -v
printf '管理入口已部署，请使用 CLI 查看状态。安装备份：%s\n' "$backup"
