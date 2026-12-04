"""Hardware smoke test: SEN55 on I2C bus 1, SSD1306 OLED on I2C bus 3.

Run on the Pi:  ~/vocmon/.venv/bin/python ~/vocmon/hw_test.py
"""
import time

from luma.core.interface.serial import i2c
from luma.core.render import canvas
from luma.oled.device import ssd1306
from sensirion_i2c_driver import I2cConnection, LinuxI2cTransceiver
from sensirion_i2c_sen5x import Sen5xI2cDevice

oled = ssd1306(i2c(port=3, address=0x3C), width=128, height=64)
with canvas(oled) as draw:
    draw.text((0, 0), "VOC monitor", fill="white")
    draw.text((0, 16), "HW test starting...", fill="white")

with LinuxI2cTransceiver("/dev/i2c-1") as transceiver:
    sen = Sen5xI2cDevice(I2cConnection(transceiver))
    sen.device_reset()
    time.sleep(1.1)
    print("Product:", sen.get_product_name(), " Serial:", sen.get_serial_number())
    sen.start_measurement()

    for i in range(15):
        time.sleep(1)
        if not sen.read_data_ready():
            continue
        v = sen.read_measured_values()
        voc = v.voc_index.scaled
        nox = v.nox_index.scaled
        pm25 = v.mass_concentration_2p5.physical
        t = v.ambient_temperature.degrees_celsius
        rh = v.ambient_humidity.percent_rh
        print(f"{i:2d}s  VOC {voc}  NOx {nox}  PM2.5 {pm25} ug/m3  {t:.1f} C  {rh:.1f} %RH")
        with canvas(oled) as draw:
            draw.text((0, 0), "HW TEST OK", fill="white")
            draw.text((0, 16), f"VOC idx: {voc}", fill="white")
            draw.text((0, 28), f"PM2.5: {pm25} ug/m3", fill="white")
            draw.text((0, 40), f"{t:.1f} C  {rh:.0f} %RH", fill="white")

    sen.stop_measurement()
print("Done. (VOC index shows nan/0 for the first ~1 min while the sensor warms up.)")
