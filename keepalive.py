"""Keeps the phone screen from timing out during a bot run: a harmless Shift keypress every 10 s (counts as user activity; WAKEUP does not).
Usage: python keepalive.py [--serial SERIAL]   (Ctrl+C / kill to stop)"""
import subprocess, sys, time
ADB = r"C:\platform-tools\adb.exe"
serial = sys.argv[sys.argv.index("--serial") + 1] if "--serial" in sys.argv else None
base = [ADB] + (["-s", serial] if serial else [])
while True:
    subprocess.run(base + ["shell", "input", "keyevent", "59"], capture_output=True)
    time.sleep(10)
