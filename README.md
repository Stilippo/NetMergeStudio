# NetMerge Studio

**GUI unificata per Windows 10/11** che combina la tua rete di casa (Ethernet / Wi-Fi) con tutti i telefoni collegati in **tethering USB** o **Hotspot Wi-Fi** per velocizzare download e upload, basata sul motore open-source [net-merge](https://github.com/net-merge/net-merge) + Wintun (senza VPS, senza account e senza VPN).

## Funzionalità principali
- **Dashboard live in tempo reale**: grafici Download/Upload aggregati e per singola scheda di rete (media mobile anti-picchi).
- **Rete Unica per router (Ethernet + Wi-Fi)**: rileva automaticamente se Ethernet e Wi-Fi sono collegati allo stesso router, li fonde in una sola scheda scegliendo la connessione più stabile (**Ethernet**) e ti permette di cambiare interfaccia con un clic.
- **Rilevamento automatico telefoni USB/Hotspot & controllo driver**: rileva Android (Tethering USB) e iPhone (Hotspot Personale), verifica automaticamente se mancano i driver USB Apple/Android e offre l'installazione opzionale con 1 clic, e avvisa se il telefono è ancora collegato allo stesso Wi-Fi del PC.
- **Anti-Blocco IPv6 per Steam & giochi**: disattiva temporaneamente IPv6 su tutte le schede fisiche durante l'aggregazione per evitare blocchi su Steam/CDN dual-stack quando i telefoni sono solo IPv4, ripristinandolo automaticamente allo stop.
- **Limitatori di banda condivisi & personalizzabili**: imposta limiti in Mbps (preset o valore custom) condivisi automaticamente tra tutte le interfacce dello stesso router, più **Cool-Down Telefoni** per evitare surriscaldamento.
- **Modalità Sistema (Tutte le App) e Proxy SOCKS5**: cambio rapido tra aggregazione di sistema via Wintun e proxy locale SOCKS5 (`127.0.0.1:1080`).
- **Fix 1-click Policy Multi-Rete Windows**: sblocca `fMinimizeConnections` così Windows mantiene attivi contemporaneamente Ethernet, Wi-Fi e telefoni USB.
- **Speedtest Multi-Connessione integrato**: testa Download e Upload reali con 4–16 flussi IPv4 paralleli.
- **Aggiornamento automatico in-app**: controlla le nuove release su GitHub e aggiorna `NetMergeStudio.exe` con un clic.

---

## Download rapido (Consigliato — Zero requisiti)
Non vuoi installare Python? Vai nella pagina **[Releases](https://github.com/Stilippo/NetMergeStudio/releases/latest)** e scarica:

- **`NetMergeStudio.exe`** — Eseguibile standalone per Windows 10/11 (64-bit). Include già tutto (`Python`, `psutil`, `net-merge.exe`, `wintun.dll` e System Tray). Doppio clic e funziona subito.

> **Nota SmartScreen**: al primo avvio Windows può mostrare *"PC protetto da Windows"* perché il binario open-source non è firmato commercialmente — clicca **Ulteriori informazioni → Esegui comunque**.

---

## Avvio da codice sorgente (per sviluppatori)
1. Clona il repository:
   ```powershell
   git clone https://github.com/Stilippo/NetMergeStudio.git
   cd NetMergeStudio
   ```
2. Installa la dipendenza Python:
   ```powershell
   pip install -r requirements.txt
   ```
3. Scarica `net-merge.exe` e `wintun.dll` dall'[ultima release di net-merge](https://github.com/net-merge/net-merge/releases/latest) (`net-merge-portable.zip`) e copiali nella cartella del progetto.
4. Avvia (preferibilmente da terminale Amministratore per la modalità Sistema):
   ```powershell
   python app/desktop_app.py
   ```

### Compilare il singolo `NetMergeStudio.exe` standalone
```powershell
pip install pyinstaller
python build/make_icon.py
python build/build_standalone.py
```
Troverai l'eseguibile autonomo in `dist/NetMergeStudio.exe`.

---

## Licenza e Crediti
- Codice sorgente di NetMerge Studio rilasciato sotto licenza **MIT** ([LICENSE](LICENSE)).
- Motore di aggregazione [net-merge](https://github.com/net-merge/net-merge) (MIT) e driver virtuale [Wintun](https://www.wintun.net/) ([THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md), [wintun-LICENSE.txt](wintun-LICENSE.txt)).
