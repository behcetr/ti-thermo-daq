#!/usr/bin/env python3
"""Record the CSV stream from thermo_daq.ino to a file.

Usage:
    pip install pyserial
    python logger.py COM3 --seconds 120 --out run1.csv      # Windows
    python logger.py /dev/ttyACM0 --seconds 120 --out run1.csv   # Linux / macOS

Close the Arduino IDE Serial Monitor first: only one program can use the port.
"""
import argparse
import sys
import time

import serial


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("port", help="serial port, e.g. COM3 or /dev/ttyACM0")
    p.add_argument("--baud", type=int, default=57600)
    p.add_argument("--seconds", type=float, default=60.0, help="how long to record")
    p.add_argument("--out", default="run.csv")
    args = p.parse_args()

    header = "t_ms,raw_cC,os_cC,ma_cC,iir_cC,isr_ticks,overruns"
    n_ok = n_bad = 0

    with serial.Serial(args.port, args.baud, timeout=1) as ser, open(args.out, "w") as f:
        # Opening the port resets the Uno; give it a moment to boot, then drop stale bytes.
        time.sleep(2.0)
        ser.reset_input_buffer()
        f.write(header + "\n")
        t_end = time.time() + args.seconds
        print(f"Recording {args.seconds:.0f} s to {args.out} ... (Ctrl+C to stop early)")
        try:
            while time.time() < t_end:
                line = ser.readline().decode("ascii", errors="ignore").strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(",")
                if len(parts) != 7 or not all(x.lstrip("-").isdigit() for x in parts):
                    n_bad += 1          # partial line at start-up or a corrupted byte
                    continue
                f.write(line + "\n")
                n_ok += 1
                if n_ok % 100 == 0:
                    print(f"  {n_ok} samples, last T = {int(parts[2]) / 100:.2f} C", end="\r")
        except KeyboardInterrupt:
            pass

    print(f"\nDone: {n_ok} samples saved, {n_bad} bad lines skipped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
