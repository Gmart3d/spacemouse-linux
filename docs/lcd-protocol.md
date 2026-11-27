# Écran LCD du SpaceMouse Enterprise — protocole (d'après SpaceLCD, licence zlib)

Source : third_party/SpaceLCD (TheHoodedFoot/SpaceLCD), vérifié sur un 256f:c633.

- Interface USB 0 (classe vendeur), **bulk OUT endpoint 0x01**, paquets de 64 octets.
- Il faut détacher le driver noyau et réclamer les interfaces 0 et 1 (libusb),
  puis les relâcher pour que `usbhid` reprenne la main. Un `libusb_reset_device`
  est fait après le claim.
- Écran 640×150, 16 bits par pixel, format BGR565 little-endian
  (R bits 0-4, G bits 5-10, B bits 11-15).
- Trame = en-tête de 512 octets + bitmap compressé en **deflate brut**
  (zlib windowBits=-15, memLevel 9, stratégie Z_FIXED). Taille compressée ≤ 65535.

## En-tête (512 octets, le reste à zéro)
| Offset | Valeur |
|--------|--------|
| 0 | effet : 0x11 = remplacement complet, 0x18 = fusion alpha (partiel), 0x14..0x17 = défilements bas/haut/gauche/droite |
| 1 | 0x0F |
| 2-3 | longueur compressée, little-endian |
| 12-15 | plein : 00 3F 01 EF ; partiel : 00 00 00 0F |

Le protocole d'initialisation/luminosité n'est pas connu (fonctions commentées dans SpaceLCD).
Sur Windows, l'écran est géré par un driver séparé `SP3_Display.inf` (MI_00).
