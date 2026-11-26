# System Architecture & Serial Protocol

## 1. System Overview

The system splits responsibilities so that **STM32** acts as a fast sensor acquisition and control node, while **PC (`serial_bridge.py` + PC app)** handles CRC verification, gesture classification, and runtime parameter tuning over **UART (`USART2`)**.

### Data & Control Flow

```text
[VL53L1X L (0x54)] ─┐
[VL53L1X C (0x56)] ─┼─► I2C1 (Expanders 0x86 & 0x84) ─► STM32 Firmware
[VL53L1X R (0x58)] ─┘                                       │          ▲
                                                            │          │
                                  TX: DIST:<L>,<C>,<R>|<CRC>\r\n       │ RX: CFG:<KEY>=<VAL>|<CRC>\r\n
                                                            ▼          │
                                                    pc_app/serial_bridge.py
                                                        │              ▲
                                            handle_event(payload)      │
                                                        ▼              │
                                             Gesture Engine & Config UI (PC)
```

---

## 2. Responsibilities: STM32 vs. PC

### STM32 Firmware (`main.c` / CubeIDE)
* Initializes I2C expanders (`EXP_LR` at `0x86`, `EXP_C` at `0x84`), wakes the three VL53L1X sensors via `XSHUT`, assigns addresses (`ADDR_L = 0x54`, `ADDR_SHIELD = 0x56`, `ADDR_R = 0x58`), and starts ranging (`DistanceMode = 1`, `TimingBudget = 20 ms`, `InterMeasurement = 25 ms`).
* Reads distances (`L`, `C`, `R`), applies basic filtering/smoothing, builds a data packet (`DIST:<L>,<C>,<R>`), computes CRC-8, appends `|<CRC8_HEX>\r\n`, and transmits it over `USART2` (`38400`, `8N1`).
* Receives configuration packets from UART, verifies their CRC-8, ignores corrupted frames, and updates runtime control variables (`COOLDOWN_MS`, `ZOOM_DELTA`, `DIST_TH`, `GEST_MS`, `SWIPE_MIN_MS`, `LOST_MS`).

### PC Layer (`pc_app/serial_bridge.py` & PC Application)
* **`pc_app/serial_bridge.py`**:
  * Connects to the serial port (`38400`, `8N1`) and automatically reconnects if the USB cable is unplugged or the port drops.
  * Reads lines, splits `<DATA>` and `<CRC8_HEX>` around `|`, recomputes CRC-8 over `<DATA>`, and drops invalid/corrupted frames.
  * Passes valid `<DATA>` strings into `handle_event(payload)`.
  * Provides a helper to build and send `<DATA>|<CRC8_HEX>\r\n` configuration packets back to STM32.
* **PC Gesture & App Logic**:
  * Inside `handle_event(payload)`, parses incoming `DIST:<L>,<C>,<R>` packets, runs swipe and zoom detection, applies cooldown/thresholds, and triggers actions in the PC app.
  * Sends parameter updates (`CFG:...`) to STM32 when tuning thresholds or timing.

---

## 3. Serial Framing & CRC-8 Specification

### Physical & Framing Parameters
* **Interface:** `USART2` (USB-UART / ST-Link VCP)
* **Baud rate:** `38400` bps
* **Frame format:** `8N1` (8 data bits, No parity, 1 stop bit)
* **Packet format (both directions):** `<DATA>|<CRC8_HEX>\r\n`
  * `<DATA>`: ASCII payload string without `|`, `\r`, or `\n`.
  * `|`: delimiter between payload and checksum.
  * `<CRC8_HEX>`: 2-character uppercase hexadecimal CRC-8 (`%02X`).
  * `\r\n`: line ending (`CR` + `LF`).

### CRC-8 Algorithm
* **Polynomial:** `0x07`
* **Initial value:** `0x00`
* **Input scope:** All bytes of `<DATA>` (excluding `|` and `\r\n`).
* **Reference implementation (C):**

```c
static uint8_t crc8(const uint8_t *data) {
    uint8_t crc = 0x00;
    uint8_t polinom = 0x07;
    while (*data != '\0') {
        crc ^= *data++;
        for (int i = 0; i < 8; i++) {
            if (crc & 0x80) crc = (uint8_t)((crc << 1) ^ polinom);
            else crc = (uint8_t)(crc << 1);
        }
    }
    return crc;
}
```

---

## 4. Packet Types & Control Variables

### Telemetry Packet: STM32 -> PC
* **Primary format:** `DIST:<t_ms>,<L>,<C>,<R>|<CRC8_HEX>\r\n`
  * `<t_ms>`: firmware timestamp in milliseconds (`uint32_t` from `HAL_GetTick()`).
  * `<L>`, `<C>`, `<R>`: measured distances in millimeters (`uint16_t`; `0` when no valid reading / out of range).
  * **Example:** `DIST:12450,320,295,350|XX\r\n`
* **Optional extended format (when per-sensor status/validity is included):**
  * `DIST:<t_ms>,<L>:<sL>,<C>:<sC>,<R>:<sR>|<CRC8_HEX>\r\n` (where `<sX>` is the sensor range status/validity code).

### Configuration Packets: PC -> STM32
* **Format:** `CFG:<PARAM_NAME>=<VALUE>|<CRC8_HEX>\r\n`
* **Control variables:**

| Parameter Name | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `COOLDOWN_MS` | `uint32_t` | `700` | Minimum lockout time (ms) between consecutive gestures to avoid false triggers. |
| `ZOOM_DELTA` | `uint16_t` | `80` | Minimum distance delta (mm) on center/Z axis to trigger `ZOOM_IN` or `ZOOM_OUT`. |
| `DIST_TH` | `uint16_t` | `700` | Maximum active range threshold (mm) for hand detection (tuning active volume, e.g. within 50–500/700 mm). |
| `GEST_MS` | `uint32_t` | `800` | Maximum time window (ms) for a valid swipe across `L <-> C <-> R`. |
| `SWIPE_MIN_MS` | `uint32_t` | `60` | Minimum time span (ms) for a swipe (filters quick approach/noise spikes). |
| `LOST_MS` | `uint32_t` | `500` | Timeout (ms) without target detection before resetting swipe state. |

* **Examples:**
  * `CFG:COOLDOWN_MS=700|<CRC>\r\n`
  * `CFG:ZOOM_DELTA=80|<CRC>\r\n`
* **Optional responses from STM32:** `ACK:<PARAM_NAME>=<VALUE>|<CRC>\r\n` or `ERR:BAD_CFG|<CRC>\r\n`.

### Logical Gestures Evaluated on PC (`handle_event`)
* `NEXT` (Swipe Right): motion across `L -> C -> R` within `[SWIPE_MIN_MS, GEST_MS)` inside active range.
* `PREV` (Swipe Left): motion across `R -> C -> L` within `[SWIPE_MIN_MS, GEST_MS)` inside active range.
* `ZOOM_IN`: hand moves closer (distance decreases by at least `ZOOM_DELTA`).
* `ZOOM_OUT`: hand moves farther (distance increases by at least `ZOOM_DELTA`).
* `RESET` (optional): return zoom / view to default (`100%`).

---

## 5. Rules for Integration & Changes

1. Document any new `<DATA>` prefix (`DIST:...`, `CFG:...`, `ACK:...`, `ERR:...`) or control parameter here before changing firmware or PC code.
2. Keep `<DATA>|<CRC8_HEX>\r\n` framing and CRC-8 (`poly=0x07`, `init=0x00`) identical across STM32 and `serial_bridge.py`.
3. Validate bounds when applying `CFG:...` updates on STM32 so invalid values cannot break sampling or gesture timing.
4. Track integration milestones, open questions, and review notes via GitHub Issues referencing the relevant modules.
