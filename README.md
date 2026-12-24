# 2012 Infiniti M37 (Y51) — Live CAN Telemetry, 12-ECU Diagnostics & Android Head-Unit APK

Live OBD-II / CAN bus cockpit built for a **2012 Infiniti M37 (Obsidian Black · VQ37VHR)** with a **KONNWEI** BLE/SPP adapter (`7B:B7:10:07:15:04`).

## Features
- **High-Speed Live CAN Gauges (~20–30 Hz RPM/Speed):** Speedometer (260 km/h), VQ37VHR Tachometer (7,500 RPM redline), 7-Speed AT Gear (`P/R/N/D/DS/M1-M7`), Odometer (`0x5C5`), 12V Battery/Alternator Voltage, Coolant & Ambient Temp, Steering Angle (`0x002`), Brake Pressure (`0x292`), 4-Wheel Speeds (`0x284/285`), Live TPMS (`0x385`), and animated **2012 Infiniti M37 Obsidian Black** Doors/Lights/Brakes model.
- **12-ECU CONSULT / UDS / OBD-II Fault Scanner:** Scans ECM (`7E0`), 7AT TCM (`7E1`), **SRS Airbag (`752`)**, ABS/VDC (`740`), Cluster (`743`), HVAC (`744`), BCM (`745`), EPS (`747`), IPDM (`74D`), I-Key (`710`), AFS (`74F`), and Sonar/AVM (`754`).
- **Hardware-Verified Y51 Active Tests:** Flash High Beams (`30 3B 20 02`), Xenon Low (`30 3B 20 01`), Front Fogs (`30 3D 20 01`), Tail/Parking (`30 3A 20 01`), Left/Right Turn Signals (`30 2F 20 02/01`), Wipers (`30 45 20 02`), Dashboard Chime (`30 10 20 01`), Rear Defogger (`74D 0A`), Cooling Fan (`74D 09`), plus custom ECU console.
- **Standalone Android Head-Unit APK (`minSdk 24`, Android 7–15):** Auto-detects **BLE GATT (`FFF0/FFF1/FFF2`)** with automatic **Classic Bluetooth SPP** fallback, fullscreen immersive landscape mode, keep-screen-on, and an in-app Bluetooth device picker (tap the top status pill).

---
