# LoRa Messenger

A simple messaging page for the Waveshare SX126X LoRa HAT on a Raspberry Pi. The Pi hosts the page and you open it from a phone or laptop, so the Pi doesn't need a screen.

![LoRa Messenger](docs/screenshot.png)

- Send and receive messages over LoRa, with no internet needed
- Set your frequency on the page; it's saved as your default (915 MHz to start)
- See who sent each message and how strong the signal was
- Try it on any computer in demo mode, with no HAT

## What you need

- A Raspberry Pi 5 with Raspberry Pi OS
- An SX126X LoRa HAT with its antenna. For 915 MHz, it must be the 850-930 MHz version (E22-900T22S).
- A second LoRa device to talk to, ideally another Pi running this app

Use a frequency that is legal where you live. 915 MHz is for the US and some other regions; Europe uses 868 MHz.

## Try the demo

You only need Python 3. There is nothing to compile or install.

| System | How |
|---|---|
| Mac or Linux | Run `./start.sh demo` |
| Windows | Double-click `start.bat` |

## Run it on the Pi

1. With the Pi off, attach the HAT and antenna. Remove the **M0** and **M1** jumpers, and set the UART jumper to **B**.
2. Copy this folder to the Pi, then run this inside it:
   ```bash
   ./start.sh
   ```
   The first run sets up the Pi and asks you to restart it with `sudo reboot`.
3. Open the page:
   - From another device on the same network: `http://raspberrypi.local:8080` (use your Pi's hostname)
   - On the Pi itself: `http://localhost:8080`

After that, it starts whenever the Pi boots.

| To do this | Run |
|---|---|
| Turn it on | `./start.sh` |
| Turn it off until the next boot | `./stop.sh` |
| Restart it after changing the code | `sudo systemctl restart lora-chat` |
| Open the Pi's page from Windows | `start.bat raspberrypi.local` |

When it starts, `./start.sh` prints a **Local URL** for this computer and a **Remote URL** for other devices on the same network, the radio's status and settings, and any error. Both real and demo mode support network access. Run it again at any time to see the URLs and status.

Only one copy runs at a time. If it's already on, `./start.sh` shows its address instead of starting another. `./stop.sh` also stops the demo on a Mac or Linux.

If you move the folder, run `bash setup.sh` again.

## Troubleshooting

The top right corner of the page shows **Connected** when the HAT is working.

| Problem | Try this |
|---|---|
| **Not connected** | Read the red message on the page, or run `./start.sh` to see it in the terminal. Check the HAT, its jumpers, and that you restarted after setup. |
| The page won't open | On the Pi, run `journalctl -u lora-chat -n 30` |
| Messages don't arrive | Both devices need the same frequency, air speed and different addresses (in **Settings**) |

## Good to know

- Messages go to everyone on the same frequency. They are not encrypted.
- The page has no password, so anyone on your network can use it.
- **Sent** means the radio accepted the message, not that someone received it.
- Text messages can be up to 2,000 bytes and are sent in chunks. Voice clips can be up to 5 seconds.
- In **Settings**, both Pis can use a higher air speed (up to 62,500 bps) to make voice clips arrive faster. Faster speed means shorter range. Both Pis must use the same speed.
- Voice clips, long messages and a changed air speed need the new version on both Pis. Short text still works with the older app.
- The history clears when the app restarts.
- The radio adds 0.125 MHz, so 915 transmits at 915.125 MHz.

## How it works

```
Browser  -->  lora_gui.py  -->  radio.py  -->  sx126x.py  -->  LoRa HAT  )))
 (page)       (web server)     (messages,      (HAT driver)
                                settings)
```

| File | Purpose |
|---|---|
| `index.html` | The page |
| `lora_gui.py` | Web server |
| `radio.py` | Messages, settings, reconnecting and the demo radio |
| `sx126x.py` | Waveshare's HAT driver, with fixes |
| `main.py` | Waveshare's original terminal demo |
| `instance.py` | Keeps a second copy from starting |
| `start.sh`, `start.bat` | Start the app |
| `stop.sh` | Stop the app |
| `setup.sh` | One-time Pi setup, including the libraries it needs |

Settings are saved in `~/.config/lora-chat/config.json`.

## Credits

`sx126x.py` and `main.py` come from Waveshare's [SX126X LoRa HAT code](https://files.waveshare.com/upload/1/18/SX126X_LoRa_HAT_CODE.zip), modified for this project.



