import time
import minimalmodbus
import serial

relay = minimalmodbus.Instrument('/dev/ttyAMA5', 1)
relay.mode = minimalmodbus.MODE_RTU
relay.serial.baudrate = 9600
relay.serial.bytesize = 8
relay.serial.parity = serial.PARITY_NONE
relay.serial.stopbits = 1
relay.serial.timeout = 1
relay.clear_buffers_before_each_transaction = True


print("CH1 开")
relay.write_bit(0, 1)
time.sleep(2)

print("CH1 关")
relay.write_bit(0, 0)
