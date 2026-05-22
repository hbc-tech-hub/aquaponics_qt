import minimalmodbus
import serial
import time

TEMP_PORT = "/dev/ttyAMA1"

def make_sensor(address=1, parity=serial.PARITY_NONE):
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


def try_read(sensor, reg, decimals=1, functioncode=3, signed=True):
    value = sensor.read_register(
        registeraddress=reg,
        number_of_decimals=decimals,
        functioncode=functioncode,
        signed=signed
    )
    return value


def main():
    # 先测试最常见组合
    test_cases = [
        {"addr": 1, "parity": serial.PARITY_NONE, "reg": 0, "decimals": 1, "fc": 3, "signed": True},
        {"addr": 1, "parity": serial.PARITY_NONE, "reg": 1, "decimals": 1, "fc": 3, "signed": True},
        {"addr": 1, "parity": serial.PARITY_NONE, "reg": 2, "decimals": 1, "fc": 3, "signed": True},
        {"addr": 1, "parity": serial.PARITY_NONE, "reg": 0, "decimals": 0, "fc": 3, "signed": True},
        {"addr": 1, "parity": serial.PARITY_NONE, "reg": 1, "decimals": 0, "fc": 3, "signed": True},
        {"addr": 1, "parity": serial.PARITY_NONE, "reg": 0, "decimals": 1, "fc": 4, "signed": True},
        {"addr": 1, "parity": serial.PARITY_EVEN, "reg": 0, "decimals": 1, "fc": 3, "signed": True},
        {"addr": 1, "parity": serial.PARITY_EVEN, "reg": 1, "decimals": 1, "fc": 3, "signed": True},
    ]

    for i, case in enumerate(test_cases, 1):
        print(f"\n=== 测试 {i} ===")
        print(case)
        try:
            sensor = make_sensor(address=case["addr"], parity=case["parity"])
            value = try_read(
                sensor,
                reg=case["reg"],
                decimals=case["decimals"],
                functioncode=case["fc"],
                signed=case["signed"]
            )
            print("读取成功:", value)
        except Exception as e:
            print("读取失败:", e)

        time.sleep(0.5)


if __name__ == "__main__":
    main()