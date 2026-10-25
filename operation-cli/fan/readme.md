# ROCK 5B+ 自动风扇阈值

2026-10-24，用户观察到约 61°C 风扇不转。软件显示过风扇 4/4、PWM 255，但随后读取实际 PWM 输出约 25%；强制满速测试后风扇能转。原 60°C 启动附近的动态低占空比可能不足以稳定起转，尚不能将此认定为唯一根因。

将风扇启动 trip 从 **60°C 提前至 50°C** 后，恢复内核 step_wise，用户确认持续转动；现场调试显示满占空比，温度下降。没有额外安装持续写 PWM 的风扇守护进程，也没有永久切换 user_space。

`rk5b-fan-threshold.service` 开机运行一次，动态查找 soc-thermal，并确认 trip 0 绑定 pwm-fan 后修改阈值。保留原来的 2°C 迟滞以及 85°C 降频/115°C critical 阈值；不改 DTB、内核或启动镜像。

部署位置：

- `/usr/local/sbin/rk5b-fan-threshold.py`
- `/etc/systemd/system/rk5b-fan-threshold.service`

在板子上查看：

```sh
systemctl status rk5b-fan-threshold.service
sensors
btop
```

回退到此板原始 60°C 阈值：

```sh
sudo systemctl disable --now rk5b-fan-threshold.service
```

服务停止时会执行 --restore。硬件/设备树变化后如果找不到对应传感器或绑定，脚本会报错，不向其他 thermal zone 写入。仍无风扇 RPM 回读；若后续再次出现 PWM 有输出而叶片不转，需要观察叶片并检查输出/连接，不能以 sysfs 数值代替实物确认。
