import argparse
import sys
import time
from typing import Optional, Tuple

import serial
from serial import SerialException
from serial.tools import list_ports

def crc8(data:bytes)->int:
    """ CRC function for data checking"""
    crc = 0x00
    polinom = 0x07
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc& 0x00:
                crc = ((crc<<1)^polinom) & 0xFF
            else:
                crc = (crc<<1) & 0xFF
    return crc

def parse_and_verify_line(raw_line: bytes) -> Tuple[bool,str,str]:
    """get and verify packet received, returns False if an error is present or True if passed tests"""
    line = raw_line.decode("utf-8",errors="replace").strip()
    if not line:
        return False,line,"empty_line"
    if "|" not in line:
        return False,line,"missing_separator"
    data, crc_str = line.rsplit("|",1)
    if not data:
        return False,line,"empty_data"
    try:
        received_crc = int(crc_str.strip(),16)
    except ValueError:
        return False, line, f"invalid_crc_hex{crc_str}"

    calculated_crc = crc8(data.encode("utf-8"))
    if calculated_crc != received_crc:
        return False, line, "invalid crc"
    return True, data, "ok"

def auto_detect_port() -> Optional[str]:
    """Function to search for a common serial port"""
    ports = list(list_ports.comports())
    if not ports:
        return None

    preferred_keywords = ("stlink", "st-link", "stm", "usb", "acm", "serial")
    for p in ports:
        desc = f"{p.device} {p.description or ''} {p.manufacturer or ''}".lower()
        if any(k in desc for k in preferred_keywords):
            return  p.device
    return ports[0].device




def handle_data(event: str) -> None:
    """FUnction to handle data received"""
    #just print the data/ events got from serial for now
    print(f"[EVENT] {event}", flush=True)


def run_bridge(
    port: Optional[str],
    baudrate: int,
    reconnect_delay: float,
    timeout: float,
    verbose_drops: bool,
) -> None:
    """Main loop for receiving data."""
    while True:
        target_port = port or auto_detect_port()
        if not target_port:
            if verbose_drops:
                print("[BRIDGE] Niciun port serial disponibil. Reincerc...", flush=True)
            time.sleep(reconnect_delay)
            continue

        try:
            print(f"[BRIDGE] Conectare la {target_port} @ {baudrate} baud...", flush=True)
            with serial.Serial(
                port=target_port,
                baudrate=baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=timeout,
            ) as ser:
                ser.reset_input_buffer()
                print(f"[BRIDGE] Conectat pe {target_port}.", flush=True)

                while True:
                    raw = ser.readline()
                    if not raw:
                        continue
                    if not raw.endswith(b"\n"):
                        # Timeout in mijlocul unei linii incomplete; asteptam restul
                        continue

                    ok, payload, reason = parse_and_verify_line(raw)
                    if ok:
                        handle_data(payload)
                    elif verbose_drops:
                        print(f"[DROP] {reason} -> {raw!r}", flush=True)

        except (SerialException, OSError) as exc:
            print(
                f"[BRIDGE] Deconectat / eroare pe {target_port}: {exc}. "
                f"Reconectare in {reconnect_delay:.1f}s...",
                flush=True,
            )
            time.sleep(reconnect_delay)


def main() -> int:
    parser = argparse.ArgumentParser(description="STM32 VL53L1X Serial Bridge cu CRC-8")
    parser.add_argument("--port", default=None, help="Ex: COM3 sau /dev/ttyACM0 (auto daca lipseste)")
    parser.add_argument("--baud", type=int, default=38400, help="Baudrate (implicit: 38400)")
    parser.add_argument("--reconnect-delay", type=float, default=1.0, help="Secunde intre incercarile de reconectare (1 secunda implicit)")
    parser.add_argument("--timeout", type=float, default=0.5, help="Read timeout in secunde")
    parser.add_argument("--quiet-drops", action="store_true", help="Ascunde liniile corupte aruncate")
    args = parser.parse_args()

    try:
        run_bridge(
            port=args.port,
            baudrate=args.baud,
            reconnect_delay=args.reconnect_delay,
            timeout=args.timeout,
            verbose_drops=not args.quiet_drops,
        )
    except KeyboardInterrupt:
        print("\n[BRIDGE] Oprit de utilizator.", flush=True)
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
