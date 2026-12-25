# Installation

Use Python 3.10 or newer. The full video pipeline has been tested on Linux with Python 3.12. You need Git, FFmpeg with the libx264 encoder, ffprobe and the Cairo graphics library. Open Sans and Noto Sans Mono give the same text spacing as the example.

## 1. Install system packages

Choose the command for your system. Skip this step if the tools and fonts are already installed.

**Ubuntu or Debian**

```sh
sudo apt install git python3 python3-venv ffmpeg libcairo2 fonts-open-sans fonts-noto-mono
```

**Arch Linux**

```sh
sudo pacman -S --needed git python ffmpeg cairo ttf-opensans noto-fonts
```

**macOS with Homebrew**

```sh
brew install git python ffmpeg cairo
brew install --cask font-open-sans font-noto-sans-mono
```

On Windows, use the Linux instructions in a WSL environment where Codex runs. Keep the Python environment and all executable paths on the same side of the Windows/WSL boundary.

## 2. Install the skill

Use the same Codex home as the desktop app or CLI. If you already have this directory, see [Updating](#updating) first. The commands below create a dedicated Python environment inside the checkout.

```sh
SKILL="${CODEX_HOME:-$HOME/.codex}/skills/osu-aim-review"
git clone https://github.com/p3nance/osu-aim-review.git "$SKILL"
cd "$SKILL"
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r scripts/requirements.txt
```

For an offline source archive, unpack it so that `SKILL.md` sits directly inside `osu-aim-review/`. Skip the clone and run the same environment commands there. The dependency installation still needs package access unless you have local wheels.

If you only want the scripts, use any checkout location. No Codex account is required to run a local review from the shell.

## 3. Check the setup

```sh
python -c "import numpy, scipy, av, cv2, cairocffi"
ffmpeg -hide_banner -encoders 2>/dev/null | grep libx264
ffprobe -version
python -m unittest discover -s tests -v
```

Open a new Codex session and invoke `$osu-aim-review`. If the skill is missing, restart Codex and check the directory for an extra nested folder. If Codex uses the wrong interpreter, point it at `$SKILL/.venv/bin/python`. In a new shell, activate the environment again before running the examples.

The [14-second sample](README.md#try-the-demo) tests video encoding too. It needs no account, music, skin, player footage or existing replay.

## First real replay

Work outside the checkout. This example assumes the environment is active, `SKILL` is set and your current directory contains `play.osr` and `map.osz`. Use your own display dimensions for the mouse grid check. For pen input, see [tablet mapping](references/analysis.md).

```sh
python "$SKILL/scripts/analyze.py" play.osr --map map.osz --out work/first \
  --blind --screen 1920 1080 --mouse-grid
python "$SKILL/scripts/replay_video.py" --analysis work/first --out review.mp4
```

The second command needs a matching chart and an eligible jump. Read `work/first/summary.json` if none are available. For a camera recording, continue with [tracking](references/camera.md) and [motion calibration](references/motion.md).

## Updating

For a Git checkout, inspect local edits before updating. Keep your own modifications if you have any.

```sh
cd "${CODEX_HOME:-$HOME/.codex}/skills/osu-aim-review"
git status --short
git pull --ff-only
.venv/bin/python -m pip install -r scripts/requirements.txt
```

For an archive installation, move the old directory aside first, unpack the new version and recreate the environment. To disable the skill, move its directory out of the skills folder and restart Codex. Store your recordings and measurements separately.
