import time
import threading
import tkinter as tk
from tkinter import ttk, messagebox

import minimalmodbus
import serial
import lgpio

# =========================
# 串口定义
# =========================
LEVEL_PORT = "/dev/ttyUSB1"   # 液位传感器：485转USB
TEMP_PORT = "/dev/ttyUSB0"    # 水温传感器：板载RS232（当前可能因硬件供电/DTR问题未通）
RELAY_PORT = "/dev/ttyAMA5"   # 继电器模块：板载RS485

LEVEL_ADDR = 1                # 液位传感器Modbus地址
TEMP_ADDR = 2                 # 水温传感器Modbus地址（不要和液位地址相同）

# =========================
# 流速传感器定义
# 隔离GPIO输入 IN1 = GPIO23
# =========================
FLOW_PIN = 23
flow_frequency = 0
flow_total_liters = 0.0
flow_lock = threading.Lock()
gpio_handle = None
flow_cb = None

# =========================
# 继电器逻辑
# 你当前现场反馈：逻辑需要反转
# True: 写1表示开
# False: 写0表示开
# =========================
RELAY_ADDR = 1
RELAY_CHANNEL_MIN = 1
RELAY_CHANNEL_MAX = 8
RELAY_ACTIVE_HIGH = False


# =========================
# 流速中断回调
# =========================
def flow_callback(chip, gpio, level, timestamp):
    global flow_frequency
    with flow_lock:
        flow_frequency += 1


def setup_flow_sensor():
    global gpio_handle, flow_cb
    if gpio_handle is not None:
        return

    gpio_handle = lgpio.gpiochip_open(0)
    lgpio.gpio_claim_input(gpio_handle, FLOW_PIN)
    flow_cb = lgpio.callback(gpio_handle, FLOW_PIN, lgpio.RISING_EDGE, flow_callback)


def cleanup_flow_sensor():
    global gpio_handle, flow_cb

    try:
        if flow_cb is not None:
            flow_cb.cancel()
    except Exception:
        pass
    finally:
        flow_cb = None

    try:
        if gpio_handle is not None:
            lgpio.gpiochip_close(gpio_handle)
    except Exception:
        pass
    finally:
        gpio_handle = None


def read_flow():
    global flow_frequency, flow_total_liters

    with flow_lock:
        pulse_count = flow_frequency
        flow_frequency = 0

    flow_l_min = pulse_count / 6.6
    liters_per_second = flow_l_min / 60.0
    flow_total_liters += liters_per_second

    return flow_l_min, flow_total_liters


# =========================
# 液位传感器（485转USB）
# =========================
def create_level_sensor():
    sensor = minimalmodbus.Instrument(LEVEL_PORT, LEVEL_ADDR)
    sensor.mode = minimalmodbus.MODE_RTU
    sensor.serial.baudrate = 9600
    sensor.serial.bytesize = 8
    sensor.serial.parity = serial.PARITY_NONE
    sensor.serial.stopbits = 1
    sensor.serial.timeout = 1
    sensor.debug = False
    sensor.clear_buffers_before_each_transaction = True
    return sensor


def read_level(sensor):
    raw = sensor.read_register(
        registeraddress=4,
        number_of_decimals=0,
        functioncode=3,
        signed=True
    )

    decimal = sensor.read_register(
        registeraddress=3,
        number_of_decimals=0,
        functioncode=3,
        signed=False
    )

    level = raw / (10 ** decimal)
    return level


# =========================
# 水温传感器（RS485转USB）
# 默认按 Modbus RTU 读取：9600，N/8/1，寄存器0x0000，功能码0x03
# 注意：如果与液位共用同一条485总线，设备地址不能重复
# =========================
def create_temp_sensor():
    sensor = minimalmodbus.Instrument(TEMP_PORT, TEMP_ADDR)
    sensor.mode = minimalmodbus.MODE_RTU
    sensor.serial.baudrate = 9600
    sensor.serial.bytesize = 8
    sensor.serial.parity = serial.PARITY_NONE
    sensor.serial.stopbits = 1
    sensor.serial.timeout = 1
    sensor.debug = False
    sensor.clear_buffers_before_each_transaction = True
    return sensor


def read_temperature(sensor):
    temp = sensor.read_register(
        registeraddress=1,
        number_of_decimals=1,
        functioncode=3,
        signed=True
    )
    return temp


# =========================
# 继电器模块（RS485，8路）
# CH1 -> 线圈0
# CH8 -> 线圈7
# =========================
def create_relay():
    relay = minimalmodbus.Instrument(RELAY_PORT, RELAY_ADDR)
    relay.mode = minimalmodbus.MODE_RTU
    relay.serial.baudrate = 9600
    relay.serial.bytesize = 8
    relay.serial.parity = serial.PARITY_NONE
    relay.serial.stopbits = 1
    relay.serial.timeout = 1
    relay.debug = False
    relay.clear_buffers_before_each_transaction = True
    return relay


def _relay_coil_addr(channel: int) -> int:
    if not (RELAY_CHANNEL_MIN <= channel <= RELAY_CHANNEL_MAX):
        raise ValueError(f"继电器通道必须在 {RELAY_CHANNEL_MIN}~{RELAY_CHANNEL_MAX} 之间，当前: {channel}")
    return channel - 1


def relay_set(relay, channel: int, state: bool):
    coil_addr = _relay_coil_addr(channel)
    if RELAY_ACTIVE_HIGH:
        value = 1 if state else 0
    else:
        value = 0 if state else 1
    relay.write_bit(coil_addr, value, functioncode=5)


def relay_on(relay, channel: int):
    relay_set(relay, channel, True)


def relay_off(relay, channel: int):
    relay_set(relay, channel, False)


class AquaponicsUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("鱼菜共生控制面板")
        self.root.geometry("980x640")
        self.root.minsize(900, 580)

        self.level_sensor = None
        self.temp_sensor = None
        self.relay = None

        self.running = False
        self.worker = None
        self.relay_states = {i: False for i in range(1, 9)}
        self.last_update_ts = "--"

        self.level_var = tk.StringVar(value="--")
        self.temp_var = tk.StringVar(value="--")
        self.flow_var = tk.StringVar(value="--")
        self.total_flow_var = tk.StringVar(value="0.000")
        self.level_status_var = tk.StringVar(value="未初始化")
        self.temp_status_var = tk.StringVar(value="未初始化")
        self.flow_status_var = tk.StringVar(value="未初始化")
        self.relay_status_var = tk.StringVar(value="未初始化")
        self.last_update_var = tk.StringVar(value="--")

        self.relay_btns = {}

        self._build_ui()
        self._init_devices()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_ui(self):
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        title = ttk.Label(self.root, text="鱼菜共生本地控制界面", font=("Arial", 20, "bold"))
        title.grid(row=0, column=0, sticky="w", padx=16, pady=(14, 8))

        content = ttk.Frame(self.root, padding=12)
        content.grid(row=1, column=0, sticky="nsew")
        content.columnconfigure(0, weight=1)
        content.columnconfigure(1, weight=1)
        content.rowconfigure(0, weight=0)
        content.rowconfigure(1, weight=1)

        # 传感器卡片
        sensor_frame = ttk.LabelFrame(content, text="传感器状态", padding=14)
        sensor_frame.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        for i in range(4):
            sensor_frame.columnconfigure(i, weight=1)

        self._metric_card(sensor_frame, 0, "水位", self.level_var, self.level_status_var, "m / 设备单位")
        self._metric_card(sensor_frame, 1, "水温", self.temp_var, self.temp_status_var, "°C")
        self._metric_card(sensor_frame, 2, "流速", self.flow_var, self.flow_status_var, "L/min")
        self._metric_card(sensor_frame, 3, "累计流量", self.total_flow_var, self.last_update_var, "L")

        # 继电器控制区
        relay_frame = ttk.LabelFrame(content, text="继电器控制（8路）", padding=14)
        relay_frame.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        for r in range(4):
            relay_frame.rowconfigure(r, weight=1)
        for c in range(2):
            relay_frame.columnconfigure(c, weight=1)

        for idx in range(1, 9):
            row = (idx - 1) // 2
            col = (idx - 1) % 2
            card = ttk.Frame(relay_frame, padding=10)
            card.grid(row=row, column=col, sticky="nsew", padx=6, pady=6)
            card.columnconfigure(1, weight=1)

            ttk.Label(card, text=f"CH{idx}", font=("Arial", 12, "bold")).grid(row=0, column=0, sticky="w")
            status = ttk.Label(card, text="关闭", width=8)
            status.grid(row=0, column=1, sticky="e")

            btn_on = ttk.Button(card, text="打开", command=lambda ch=idx: self.set_relay(ch, True))
            btn_on.grid(row=1, column=0, sticky="ew", pady=(8, 0), padx=(0, 4))

            btn_off = ttk.Button(card, text="关闭", command=lambda ch=idx: self.set_relay(ch, False))
            btn_off.grid(row=1, column=1, sticky="ew", pady=(8, 0), padx=(4, 0))

            self.relay_btns[idx] = {"status": status, "on": btn_on, "off": btn_off}

        # 日志区
        log_frame = ttk.LabelFrame(content, text="运行日志", padding=10)
        log_frame.grid(row=1, column=1, sticky="nsew", padx=(6, 0))
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)

        self.log_text = tk.Text(log_frame, height=18, wrap="word")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scrollbar.set)

        # 底部按钮
        bottom = ttk.Frame(self.root, padding=(16, 4, 16, 16))
        bottom.grid(row=2, column=0, sticky="ew")
        bottom.columnconfigure(0, weight=1)

        left = ttk.Frame(bottom)
        left.grid(row=0, column=0, sticky="w")
        ttk.Button(left, text="开始采集", command=self.start_monitor).grid(row=0, column=0, padx=(0, 8))
        ttk.Button(left, text="停止采集", command=self.stop_monitor).grid(row=0, column=1, padx=(0, 8))
        ttk.Button(left, text="继电器全关", command=self.all_relays_off).grid(row=0, column=2)

        right = ttk.Frame(bottom)
        right.grid(row=0, column=1, sticky="e")
        ttk.Label(right, text="继电器状态：").grid(row=0, column=0, sticky="e")
        ttk.Label(right, textvariable=self.relay_status_var).grid(row=0, column=1, sticky="e", padx=(0, 16))
        ttk.Label(right, text="最后更新：").grid(row=0, column=2, sticky="e")
        ttk.Label(right, textvariable=self.last_update_var).grid(row=0, column=3, sticky="e")

    def _metric_card(self, parent, col, title, value_var, status_var, unit_text):
        card = ttk.Frame(parent, padding=10)
        card.grid(row=0, column=col, sticky="nsew", padx=6)
        card.columnconfigure(0, weight=1)

        ttk.Label(card, text=title, font=("Arial", 12, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(card, textvariable=value_var, font=("Arial", 22, "bold")).grid(row=1, column=0, sticky="w", pady=(8, 2))
        ttk.Label(card, text=unit_text).grid(row=2, column=0, sticky="w")
        ttk.Label(card, textvariable=status_var).grid(row=3, column=0, sticky="w", pady=(8, 0))

    def log(self, msg: str):
        ts = time.strftime("%H:%M:%S")
        self.log_text.insert("end", f"[{ts}] {msg}\n")
        self.log_text.see("end")

    def _init_devices(self):
        # 流速
        try:
            setup_flow_sensor()
            self.flow_status_var.set("已初始化")
            self.log(f"流速传感器初始化成功，GPIO={FLOW_PIN}")
        except Exception as e:
            self.flow_status_var.set("初始化失败")
            self.log(f"流速传感器初始化失败: {e}")

        # 液位
        try:
            self.level_sensor = create_level_sensor()
            self.level_status_var.set("已初始化")
            self.log(f"液位传感器初始化成功，端口={LEVEL_PORT}，地址={LEVEL_ADDR}")
        except Exception as e:
            self.level_status_var.set("初始化失败")
            self.log(f"液位传感器初始化失败: {e}")

        # 水温
        try:
            self.temp_sensor = create_temp_sensor()
            self.temp_status_var.set("已初始化")
            self.log(f"水温传感器初始化成功，端口={TEMP_PORT}，地址={TEMP_ADDR}")
        except Exception as e:
            self.temp_status_var.set("初始化失败")
            self.log(f"水温传感器初始化失败: {e}")

        # 继电器
        try:
            self.relay = create_relay()
            self.relay_status_var.set("已初始化")
            self.log(f"继电器模块初始化成功，端口={RELAY_PORT}")
        except Exception as e:
            self.relay_status_var.set("初始化失败")
            self.log(f"继电器模块初始化失败: {e}")

        self.refresh_relay_labels()

    def start_monitor(self):
        if self.running:
            self.log("采集已在运行")
            return
        self.running = True
        self.worker = threading.Thread(target=self.monitor_loop, daemon=True)
        self.worker.start()
        self.log("开始采集")

    def stop_monitor(self):
        self.running = False
        self.log("停止采集")

    def monitor_loop(self):
        while self.running:
            level_val = None
            temp_val = None
            flow_val = None
            total_val = None

            # 液位
            try:
                if self.level_sensor is not None:
                    level_val = read_level(self.level_sensor)
                    self.level_status_var.set("通信正常")
                else:
                    self.level_status_var.set("未连接")
            except Exception as e:
                self.level_status_var.set("读取失败")
                self.log(f"液位读取失败: {e}")

            # 温度
            try:
                if self.temp_sensor is not None:
                    temp_val = read_temperature(self.temp_sensor)
                    self.temp_status_var.set("通信正常")
                else:
                    self.temp_status_var.set("未连接")
            except Exception as e:
                self.temp_status_var.set("读取失败")
                self.log(f"水温读取失败: {e}")

            # 流速
            try:
                flow_val, total_val = read_flow()
                self.flow_status_var.set("通信正常")
            except Exception as e:
                self.flow_status_var.set("读取失败")
                self.log(f"流速读取失败: {e}")

            def apply_updates():
                if level_val is not None:
                    self.level_var.set(f"{level_val:.2f}")
                if temp_val is not None:
                    self.temp_var.set(f"{temp_val:.1f}")
                else:
                    self.temp_var.set("--")
                if flow_val is not None:
                    self.flow_var.set(f"{flow_val:.2f}")
                if total_val is not None:
                    self.total_flow_var.set(f"{total_val:.3f}")
                self.last_update_var.set(time.strftime("%H:%M:%S"))

            self.root.after(0, apply_updates)
            time.sleep(1.0)

    def refresh_relay_labels(self):
        for ch in range(1, 9):
            state = self.relay_states[ch]
            self.relay_btns[ch]["status"].configure(text="开启" if state else "关闭")

    def set_relay(self, channel: int, state: bool):
        if self.relay is None:
            messagebox.showerror("错误", "继电器未初始化")
            return

        try:
            relay_set(self.relay, channel, state)
            self.relay_states[channel] = state
            self.refresh_relay_labels()
            self.log(f"CH{channel} {'打开' if state else '关闭'} 成功")
        except Exception as e:
            self.log(f"CH{channel} 控制失败: {e}")
            messagebox.showerror("继电器控制失败", str(e))

    def all_relays_off(self):
        if self.relay is None:
            messagebox.showerror("错误", "继电器未初始化")
            return

        failed = []
        for ch in range(1, 9):
            try:
                relay_off(self.relay, ch)
                self.relay_states[ch] = False
            except Exception:
                failed.append(ch)

        self.refresh_relay_labels()
        if failed:
            self.log(f"部分继电器关闭失败: {failed}")
            messagebox.showwarning("提示", f"以下通道关闭失败: {failed}")
        else:
            self.log("全部继电器已关闭")

    def on_close(self):
        self.running = False
        try:
            self.all_relays_off()
        except Exception:
            pass
        cleanup_flow_sensor()
        self.root.destroy()


def main():
    root = tk.Tk()
    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:
        pass
    app = AquaponicsUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
