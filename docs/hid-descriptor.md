# SpaceMouse Enterprise (256f:c633) — descripteur HID décodé

Source : `/sys/class/hidraw/hidraw1/device/report_descriptor`, relevé le 2026-09-17.

## USB
- Interface 0 : classe 0xFF (vendor), 1 endpoint **EP1 OUT bulk 64 octets**, aucun driver noyau. C'est l'écran LCD (cf. projet SpaceLCD).
- Interface 1 : HID, EP2 IN 16 octets (interrupt, 1 ms), EP3 OUT 8 octets. Pris par `usbhid` / `hid-generic`.

## Rapports d'entrée (Input)
| ID | Contenu | Taille |
|----|---------|--------|
| 0x01 | X, Y, Z, Rx, Ry, Rz en int16 LE, plage logique ±350 | 1+12 |
| 0x03 | 31 boutons, 1 bit chacun (+1 bit de bourrage) | 1+4 |
| 0x1C | 6 codes bouton (usage Button 0..255), 8 bits chacun | 1+6 |
| 0x1D | 6 codes bouton (usage Button 0..255), 8 bits chacun | 1+6 |

## Rapport de sortie (Output)
| ID | Contenu |
|----|---------|
| 0x04 | 2 bits LED (usages 0x4B, 0x4C page LED) |

## Rapports Feature (page vendeur 0xFF00, usage 0x3A)
IDs 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x0F, 0x11, 0x13, 0x14, 0x15, 0x19, 0x1A
Tailles de 1 à 7 octets. Usages vendeur 0x20..0x32. Rôle à déterminer (config, firmware, sensibilité ?).
