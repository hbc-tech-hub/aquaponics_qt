import time
import threading
import minimalmodbus
import serial
import lgpio


# =========================
# 串口定义
# =========================
LEVEL_PORT = "/dev/ttyUSB1"   # 液位传感器：485转USB
TEMP_PORT = "/dev/ttyUSB0"    # 水温传感器：板载RS232
RELAY_PORT = "/dev/ttyAMA5"   # 继电器模块：板载RS485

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
# 流速中断回调
# =========================
def flow_callback(chip, gpio, level, timestamp):
    global flow_frequency
    with flow_lock:
        flow_frequency += 1


def setup_flow_sensor():
    global gpio_handle, flow_cb

    gpio_handle = lgpio.gpiochip_open(0)
    lgpio.gpio_claim_input(gpio_handle, FLOW_PIN)
    flow_cb = lgpio.callback(gpio_handle, FLOW_PIN, lgpio.RISING_EDGE, flow_callback)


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
    sensor = minimalmodbus.Instrument(LEVEL_PORT, 1)  # 地址按实际修改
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
# 水温传感器（USB读取 RS485 Modbus RTU）
# 协议：
# 从站地址：1
# 波特率：9600
# 功能码：03
# 温度寄存器：0000
# 分辨率：0.1°C
# =========================
def create_temp_sensor():
    sensor = minimalmodbus.Instrument(TEMP_PORT, 1)  # 设备地址 0x01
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
        registeraddress=0,      # 协议图中寄存器 0000
        number_of_decimals=1,   # 分辨率 0.1°C
        functioncode=3,
        signed=True
    )
    return temp


# =========================
# 继电器模块（RS485，8路）
# CH1 -> 0
# CH2 -> 1
# ...
# CH8 -> 7
# =========================
RELAY_ADDR = 1
RELAY_CHANNEL_MIN = 1
RELAY_CHANNEL_MAX = 8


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


def _relay_coil_addr(channel):
    """
    把用户理解的 CH1~CH8
    转成 Modbus 线圈地址 0~7
    """
    if not (RELAY_CHANNEL_MIN <= channel <= RELAY_CHANNEL_MAX):
        raise ValueError(f"继电器通道必须在 {RELAY_CHANNEL_MIN}~{RELAY_CHANNEL_MAX} 之间，当前: {channel}")
    return channel - 1


def relay_on(relay, channel):
    coil_addr = _relay_coil_addr(channel)
    relay.write_bit(coil_addr, 0, functioncode=5)


def relay_off(relay, channel):
    coil_addr = _relay_coil_addr(channel)
    relay.write_bit(coil_addr, 1, functioncode=5)


def relay_pulse(relay, channel, duration=2.0):
    """
    打开指定通道一段时间后自动关闭
    """
    relay_on(relay, channel)
    time.sleep(duration)
    relay_off(relay, channel)


# =========================
# 主程序
# =========================
def main():
    level_sensor = None
    temp_sensor = None
    relay = None

    try:
        setup_flow_sensor()
        print(f"流速传感器已初始化，GPIO = {FLOW_PIN}")
    except Exception as e:
        print("流速传感器初始化失败:", e)

    try:
        level_sensor = create_level_sensor()
        print(f"液位传感器已初始化，串口 = {LEVEL_PORT}")
    except Exception as e:
        print("液位传感器初始化失败:", e)

    try:
        temp_sensor = create_temp_sensor()
        print(f"水温传感器已初始化，串口 = {TEMP_PORT}")
    except Exception as e:
        print("水温传感器初始化失败:", e)

    try:
        relay = create_relay()
        print(f"继电器模块已初始化，串口 = {RELAY_PORT}")
    except Exception as e:
        print("继电器模块初始化失败:", e)

    try:
        if relay:
            print("继电器自检：CH1 打开 1 秒")
            relay_pulse(relay, 1, duration=1.0)
    except Exception as e:
        print("继电器自检失败:", e)

    try:
        if relay:
            print("测试继电器 CH1")
            relay_on(relay, 1)
            time.sleep(2)
            relay_off(relay, 1)
    except Exception as e:
        print("继电器测试失败:", e)

    print("开始采集数据...\n")

    try:
        while True:
            loop_start = time.time()

            try:
                if level_sensor:
                    level = read_level(level_sensor)
                    print(f"当前水位: {level}")
            except Exception as e:
                print("液位读取失败:", e)

            try:
                if temp_sensor:
                    temp = read_temperature(temp_sensor)
                    print(f"当前水温: {temp:.1f} °C")
            except Exception as e:
                print("水温读取失败:", e)

            elapsed = time.time() - loop_start
            if elapsed < 1.0:
                time.sleep(1.0 - elapsed)

            try:
                flow_l_min, total_liters = read_flow()
                print(f"当前流速: {flow_l_min:.2f} L/min")
                print(f"累计流量: {total_liters:.3f} L")
            except Exception as e:
                print("流速读取失败:", e)

            print("-" * 40)

    except KeyboardInterrupt:
        print("程序结束")
    finally:
        try:
            if flow_cb is not None:
                flow_cb.cancel()
        except Exception:
            pass

        try:
            if gpio_handle is not None:
                lgpio.gpiochip_close(gpio_handle)
        except Exception:
            pass


if __name__ == "__main__":
    main()

