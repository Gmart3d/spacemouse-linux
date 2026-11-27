# Rhino 8 under Wine with a SpaceMouse

Rhino's 3Dconnexion plugin (`Plug-ins\3dxrhino.rhp`) contains two input paths: the
3DxWare client library (`libtdx`, "S80" transport to `3DxService.exe`, undocumented) and a
direct HID reader based on Windows **Raw Input** (usage page 1, usage 8). The second path
works under Wine: no fake 3DxService is needed.

## How it works

1. The daemon owns the real device and publishes a **virtual SpaceMouse** through
   `/dev/uhid` (vendor 256F, product C6FF). It carries the six axes and only the
   buttons that have no driver action, so Rhino and the driver never both react to a key.
2. Wine's `winebus.sys` exposes that hidraw node as a Windows HID device. Rhino's plugin
   picks it up through Raw Input.

## One-time prefix setup

```bash
tools/wine-setup.sh "$HOME/path/to/your/wine-prefix"
```

The script sets these keys under `HKLM\System\CurrentControlSet\Services\WineBus`:

| Key | Value | Why |
|---|---|---|
| `DisableInput` | 1 | Stops winebus from also exposing the evdev node, which doubled every event |
| `Devices\256F/<real PID>\Hidraw` | 0 | Hides the physical devices from Wine |
| `Devices\256F/C6FF\Hidraw` | 1 | Exposes the virtual device |

Restart the application afterwards: winebus reads its configuration when the prefix starts.

Tested with Rhino 8.34 on Wine 11 staging.
