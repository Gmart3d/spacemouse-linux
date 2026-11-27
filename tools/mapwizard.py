#!/usr/bin/env python3
"""Assistant de cartographie des boutons du SpaceMouse.

Demande d'appuyer sur chaque bouton nommé, enregistre le code 0x1C reçu et
écrit daemon/keymap_enterprise.json. Entrée pour passer un bouton, q pour finir.
"""
import asyncio, json, os, sys, termios, tty
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from daemon.device import enumerate_devices, SpaceMouse

BUTTONS = ["MENU", "FIT", "T (Top)", "R (Right)", "F (Front)", "B (Back, si présent)",
           "ROLL+ (rotation horaire)", "ROLL- (si présent)", "ISO1", "ISO2 (si présent)",
           "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12",
           "ESC", "ALT", "SHIFT", "CTRL", "LOCK (cadenas)", "ENTER", "DELETE", "TAB", "SPACE",
           "V1", "V2", "V3", "ROTATION (verrou rotation)", "PAN/ZOOM (verrou)"]

async def main():
    devs = enumerate_devices()
    if not devs: sys.exit("aucun SpaceMouse")
    dev = SpaceMouse(devs[0], grab=False); dev.open(); dev.attach(asyncio.get_running_loop())
    got = asyncio.Queue()
    dev.on_key = lambda c, p: got.put_nowait(c) if p else None
    result = {}
    out = os.path.join(os.path.dirname(__file__), "..", "daemon", "keymap_enterprise.json")
    if os.path.exists(out):
        result = json.load(open(out))
    print("Appuie sur le bouton demandé. Entrée = passer, q = terminer.\n")
    for name in BUTTONS:
        print(f"→ {name:32s} ", end="", flush=True)
        # vider la file
        while not got.empty(): got.get_nowait()
        task = asyncio.ensure_future(got.get())
        key = asyncio.ensure_future(asyncio.get_running_loop().run_in_executor(None, _getch))
        done, _ = await asyncio.wait({task, key}, return_when=asyncio.FIRST_COMPLETED)
        if key in done:
            task.cancel()
            if key.result() == "q": break
            print("(passé)"); continue
        key.cancel()
        code = task.result()
        result[str(code)] = name.split(" (")[0]
        print(f"code {code} (0x{code:02x})")
    json.dump(result, open(out, "w"), indent=2, ensure_ascii=False)
    print(f"\nEnregistré : {out}\n{json.dumps(result, indent=2, ensure_ascii=False)}")

def _getch():
    fd = sys.stdin.fileno(); old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd); return sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)

if __name__ == "__main__":
    try: asyncio.run(main())
    except KeyboardInterrupt: pass
