# Recherche : protocole client 3DxWare (pour émuler 3DxService sous Wine)

Synthèse d'une recherche web du 2026-09-17. Sources détaillées en bas.

## Conclusions
1. `siapp.lib` (SDK 3.x) n'est qu'un thunk : il charge `siappdll.dll` et résout les `Si*` par
   `GetProcAddress`. Le vrai protocole est dans `siappdll.dll` / `s80trans.dll` (fermés).
2. Transport « S80 » (SpaceWare 8.0, id 30) : le driver poste le message enregistré
   `RegisterWindowMessage("SpaceWareMessage00")` à la fenêtre donnée à `SiOpen`.
   **La signification de wParam/lParam et le canal qui porte la charge `SiSpwEvent` ne sont
   documentés nulle part.** Le plugin Rhino (`libtdx::s80trans`) implémente ce transport en interne.
   Il faudrait le désassembler pour l'émuler.
3. Autres transports 3Dconnexion : MWMTRANS (id 10, ancien, WM_COPYDATA), KMJTRANS
   (émulation clavier/souris/joystick), PXYTRANS (id 5), KBDTRANS (id 50), HIDDEV, RawInput,
   DirectInput, 3DXNLSERVERTRANS (navlib).
4. navlib (SDK 4, 3DxWare 10.5.6+) : API par propriétés, IPC natif non documenté, mais un
   transport **WAMP sur WebSocket** est public : `https://127.51.68.120:8181/3dconnexion/nlproxy`
   puis `wss://127.51.68.120:<port>` (défaut 8182). Émulable pour les clients navlib.
5. API COM `TDxInput.Device` (CLSID 82C5AB54-C92C-4D52-AAC5-27E25E22604C) : émulée en open
   source par OpenNDOF et spacenav_win32/AerionInput.
6. Aucun bug Wine ni projet émulant 3DxService sous Wine n'existe.

## Ce qui compte pour Rhino
Le plugin `3dxrhino.rhp` embarque libtdx **et** un lecteur Raw Input (page 1, usage 8).
La voie Raw Input via winebus est donc la voie principale. L'émulation S80 est le plan B,
coûteux (rétro-ingénierie du plugin).

## SpaceMouse Enterprise : détails HID confirmés (wiki openantz)
- 0x01 : 6 axes int16 (13 octets).
- 0x03 : bitmap 32 bits, bits utilisés 0-2, 4-5, 8, 10, 12-26.
- 0x1C : jusqu'à 6 codes de touche entiers (1..176), = position de bit + 1 ; ENTER = 36 hors plage 32 bits.
- 0x1D : mêmes codes pour les touches à **double fonction maintenues** (appui long).
  Un appui long génère un 0x1D puis un 0x03/0x1C « tout relâché ».
- Feature 0x14 : masque 4 octets des boutons produisant un appui long (défaut 0).
- Feature 0x15 : durée d'appui long, 1 octet, unités de 4 ms, défaut 175 (700 ms).
- Codes V3DK : MENU=1 FIT=2 TOP=3 LEFT=4 RIGHT=5 FRONT=6 BOTTOM=7 BACK=8 ROLL_CW=9 ROLL_CCW=10
  ISO1=11 ISO2=12 1..10=13..22 ESC=23 ALT=24 SHIFT=25 CTRL=26 ROTATE=27 PANZOOM=28 DOMINANT=29
  PLUS=30 MINUS=31 SPIN_CW/CCW=32/33 TILT_CW/CCW=34/35 ENTER=36 DEL=37 F1..F24=41..64.
- Mapping evdev de spacenavd (dev.c, bnhack_sment) : 256 menu, 257 fit, 258 T, 260 R, 261 F,
  264 roll, 266 iso, 268-277 = 1..10, 278 esc, 279 alt, 280 shift, 281 ctrl, 282 lock,
  291 enter, 292 delete, 332/333 = 11/12, 358-360 = V1..V3, 430 tab, 431 space.

## Sources
- siapp.c (McNeel) : https://github.com/mcneel/rhino-developer-samples/blob/8/cpp/SampleSpaceBallLib/Src/siapp.c
- Exemple client Rhino : https://github.com/mcneel/rhino-developer-samples/blob/8/cpp/SampleSpaceGizmo/SampleSpaceGizmoWnd.cpp
- SDK 3.x headers : https://github.com/notlion/Splat/tree/master/deps/3DxWare%20SDK/Inc
- SDK 3.4.0 complet : https://github.com/VictorCeballos/3DxWare/tree/master/3.4.0
- SDK 4 navlib + wamp : https://github.com/Akwaland/3DxWareSDK
- navlib stub FreeCAD : https://github.com/FreeCAD/FreeCAD/blob/main/src/3rdParty/3Dconnexion/src/navlib_stub.c
- Émulateur siappdll : https://github.com/lukenuttall/SpaceNavigatorEmulator
- TDxInput COM open source : https://github.com/bpmcgill/OpenNDOF , https://github.com/5263/spacenav/tree/master/trunk/spacenav_win32
- HID Enterprise : https://github.com/openantz/antz/wiki/3D-Mouse
- spacenavd dev.c : https://github.com/FreeSpacenav/spacenavd/blob/master/src/dev.c
