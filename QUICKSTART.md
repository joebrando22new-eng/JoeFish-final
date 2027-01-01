# JoeFish Quick Start

## 1. Install
Run `JoeFish-2.0.7-Setup-x64.exe` and finish setup.

## 2. Launch
Open **JoeFish** (right-click -> Run as Administrator if your game/browser is admin).

## 3. Open the game
Open your fish game in Chrome and leave it visible (not minimized).

## 4. Hook the game window
- Click the capture/hook button in JoeFish.
- Pick your game window from the **dropdown menu** (e.g. the Chrome tab/window with the game).
- If the preview is black, pick **Screen** instead of the window, or run Chrome with `--remote-debugging-port=9222` and use browser hook mode.

## 5. Calibrate (first time)
- Make sure the balance/bet boxes line up with the game HUD.
- If balance reads wrong, enable `auto_field` in config or recalibrate the profile rect.

## 6. Start
- Start in dry/test mode first.
- Confirm balance reads and shots look correct before any live use.

## Troubleshooting
- **No windows in dropdown:** relaunch JoeFish as Administrator; close extra JoeFish/WebView2 instances.
- **Invalid capture constraints:** update to the latest build (this build removes the bad constraint).
- **Black preview:** do not minimize the game window; try Screen capture or browser/CDP hook.
- **Wrong balance/1/0 reads:** HUD rect is not calibrated for this window/viewport.
- **Nothing hooks:** make sure the game window is visible and JoeFish is running.
