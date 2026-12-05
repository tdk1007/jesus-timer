# Jesus Timer

A 40-second countdown for iPhone, driven by an Xbox controller. One static page, no login, no backend.

## Set up on the iPhone (once)

1. **Pair the controller.** On the iPhone: Settings → Bluetooth (leave the screen open). On the
   Xbox controller, turn it on with the Xbox button, then hold the small **pair button on top**
   (next to the charging port) until the Xbox light **flashes fast**. Tap "Xbox Wireless
   Controller" when it shows up under Other Devices.
2. **Open https://tdk1007.github.io/jesus-timer/?big in Safari** and keep using it in Safari.
   Don't use Add to Home Screen: iPhone blocks game controllers in Home Screen web apps.
3. For more screen, tap the page menu button in the address bar and choose **Hide Toolbar**
   (on older iOS it's under **aA**).
4. **Turn the sound up.** Flip the ringer switch on (no orange showing) and press volume up.
   The page also asks iOS to play sound even when silenced, but the ringer on is the safe bet.

## Every time you play

1. Open the app from the Home Screen.
2. **Tap the screen once** ("Tap to start"). This one tap turns the sound on. iPhone won't let a
   web page make sound until you touch the screen, and a controller press doesn't count.
3. **Press any button on the controller** so Safari notices it. The small text at the bottom
   changes to "Controller connected".
4. Play:
   - **A**: start / pause / resume. At 0, A silences the buzzer and starts a new round.
   - **B**: reset to 40.0 and silence the buzzer.

The picture changes as time runs down: ready → running → halfway (20 s left) → final 5 → time's up.
The only sound is the buzzer at 0 (about 3 seconds of ring-ring, with the screen flashing).

If you leave the app and come back and the "Tap to start" screen shows again, tap once more:
iOS paused the sound while you were away.

**Screen dims mid-round?** The page asks iOS to keep the screen awake, but if it still dims, set
Settings → Display & Brightness → Auto-Lock → **Never** while playing.

## Testing on a computer

Open `index.html` through any local web server (e.g. `python3 -m http.server`). Keyboard
fallback: **Space = A**, **R = B**. A controller plugged into the computer works too.

Automated checks (fake controller + fake clock, plus a real-time pause/resume accuracy test):

```bash
python3 -m http.server 8766 &
URL=http://127.0.0.1:8766/index.html node tests/run_tests.js --shots   # needs Playwright, Node 20+
```

## Images

Generated with Nano Banana (Google's Gemini image model) by `gen_images.py`. It sends the
reference photos in `refs/` (kept out of git) plus one prompt per state. The prompts are at the top
of the script. It uses the Antigravity CLI's built-in image generator first (no API cost), and
switches to the paid Gemini API only if Antigravity runs out of quota.

- `python3 gen_images.py running` makes new candidates for one state.
- `contact_sheet.html` shows every candidate. The ones in use have a green border.
- **To swap an image**, edit `picks.json` (e.g. `"final5": "final5_2"`) and run
  `python3 gen_images.py --finalize`. That rebuilds `assets/<state>.webp` (800 px WebP), the
  icons and the contact sheet.
