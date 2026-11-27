#!/usr/bin/env python3
"""Phase 1 : lecture brute des rapports HID du SpaceMouse Enterprise.

Affiche les 6 axes (rapport 1), les 31 boutons (rapport 3) et tout rapport
inconnu, sans aucune dépendance externe. Ctrl+C pour quitter.
"""
import glob, os, struct, sys, time

def find_device():
    for path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent = open(os.path.join(path, "device", "uevent")).read()
        if "3Dconnexion" in uevent or "256F" in uevent.upper():
            return "/dev/" + os.path.basename(path)
    return None

def main():
    dev = sys.argv[1] if len(sys.argv) > 1 else find_device()
    if not dev:
        sys.exit("Aucun SpaceMouse trouvé dans /sys/class/hidraw")
    try:
        fd = os.open(dev, os.O_RDONLY)
    except PermissionError:
        sys.exit(f"Pas d'accès à {dev} : installer la règle udev (voir udev/99-spacemouse.rules)")
    print(f"Lecture de {dev}  (bouge le capteur, appuie sur des boutons, Ctrl+C pour sortir)")
    buttons_prev = 0
    last_axes = None
    t0 = time.monotonic(); n = 0
    while True:
        data = os.read(fd, 64)
        n += 1
        rid = data[0]
        if rid == 1 and len(data) >= 13:
            axes = struct.unpack("<6h", data[1:13])
            if axes != last_axes:
                x, y, z, rx, ry, rz = axes
                rate = n / (time.monotonic() - t0)
                print(f"\rAXES  T=({x:5d},{y:5d},{z:5d})  R=({rx:5d},{ry:5d},{rz:5d})  {rate:5.0f} rap/s   ", end="", flush=True)
                last_axes = axes
        elif rid == 3 and len(data) >= 5:
            bits = int.from_bytes(data[1:5], "little")
            changed = bits ^ buttons_prev
            for i in range(32):
                if changed & (1 << i):
                    state = "APPUI " if bits & (1 << i) else "RELACHE"
                    print(f"\nBOUTON {i+1:2d} {state}   (bitmap=0x{bits:08x})")
            buttons_prev = bits
        else:
            print(f"\nRAPPORT id={rid:#04x} len={len(data)} data={data.hex(' ')}")

if __name__ == "__main__":
    main()
