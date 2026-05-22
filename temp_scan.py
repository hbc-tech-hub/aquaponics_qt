import minimalmodbus
import serial
import time

TEMP_PORT = "/dev/ttyAMA3"

test_cases = []

for addr in range(1, 6):
    for parity in [serial.PARITY_NONE, serial.PARITY_EVEN]:
        for reg in [0, 1, 2]:
            for fc in [3, 4]:
                test_cases.append({
                    "addr": addr,
                    "parity": parity,
                    "reg": reg,
                    "decimals": 1,
                    "fc": fc,
                    "signed": True
                })

def make_sensor(address, parity):
    sensor = minimalmodbus.Instrument(TEMP_PORT, address)
    sensor.mode = minimalmodbus.MODE_RTU
    sensor.serial.baudrate = 9600
    sensor.serial.bytesize = 8
    sensor.serial.parity = parity
    sensor.serial.stopbits = 1
    sensor.serial.timeout = 1
    sensor.clear_buffers_before_each_transaction = True
    sensor.debug = False
    return sensor

for i, case in enumerate(test_cases, 1):
    print(f"\n=== 测试 {i} === {case}")
    try:
        sensor = make_sensor(case["addr"], case["parity"])
        value = sensor.read_register(
            registeraddress=case["reg"],
            number_of_decimals=case["decimals"],
            functioncode=case["fc"],
            signed=case["signed"]
        )
        print("读取成功:", value)
    except Exception as e:
        print("读取失败:", e)

    time.sleep(0.2)