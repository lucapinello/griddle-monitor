#!/usr/bin/env bash
#
# Griddle Monitor installer for Raspberry Pi (and other Debian-like systems).
#
#   git clone https://github.com/lucapinello/griddle-monitor.git
#   cd griddle-monitor
#   ./install.sh
#
# It creates a virtual environment, installs the right dependencies for the
# Python version found, and installs a systemd service that starts the app
# on boot. It is safe to run again, for example after a `git pull`.
#
# Options:
#   --no-service      set up the virtual environment only
#   --print-service   print the systemd unit that would be installed and exit
#   -h, --help        show this help

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="griddle-monitor"
RUN_USER="${SUDO_USER:-$(id -un)}"
RUN_GROUP="$(id -gn "$RUN_USER")"
PORT=5001
INSTALL_SERVICE=1

say()  { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# The unit is built from the template in the repo, with this machine's
# user and install path filled in.
render_service() {
    sed -e "s|^User=.*|User=${RUN_USER}|" \
        -e "s|^Group=.*|Group=${RUN_GROUP}|" \
        -e "s|^WorkingDirectory=.*|WorkingDirectory=${APP_DIR}|" \
        -e "s|^ExecStart=.*|ExecStart=${APP_DIR}/venv/bin/python ${APP_DIR}/app.py|" \
        "${APP_DIR}/${SERVICE_NAME}.service"
}

for arg in "$@"; do
    case "$arg" in
        --no-service)    INSTALL_SERVICE=0 ;;
        --print-service) render_service; exit 0 ;;
        -h|--help)       sed -n '2,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *)               die "Unknown option: $arg (try --help)" ;;
    esac
done

if [ "$(id -u)" -eq 0 ] && [ -z "${SUDO_USER:-}" ]; then
    die "Run this as your normal user, not as root. It asks for sudo when needed."
fi

cd "$APP_DIR"

# --- Python -----------------------------------------------------------------
say "Checking Python"
command -v python3 >/dev/null 2>&1 || die "python3 not found. Install it with: sudo apt-get install -y python3"
PY_VERSION="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
echo "Found Python ${PY_VERSION}"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)' \
    || die "Python 3.7 or newer is required."

if ! python3 -c 'import venv, ensurepip' >/dev/null 2>&1; then
    say "Installing python3-venv (needs sudo)"
    sudo apt-get update
    sudo apt-get install -y python3-venv
fi

# --- Virtual environment ----------------------------------------------------
if [ ! -x venv/bin/python ]; then
    say "Creating virtual environment"
    python3 -m venv venv
fi

say "Installing dependencies"
venv/bin/python -m pip install --quiet --upgrade pip setuptools wheel \
    || warn "Could not upgrade pip, continuing with the bundled version."

if python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)'; then
    REQUIREMENTS=requirements.txt
else
    REQUIREMENTS=requirements-rpi.txt   # Python 3.7: Raspbian Buster, Volumio
fi
echo "Using ${REQUIREMENTS}"
venv/bin/python -m pip install -r "$REQUIREMENTS"
venv/bin/python -W ignore -c 'import flask, flask_socketio, tinytuya' \
    || die "Dependencies were installed but cannot be imported."

# --- Device credentials -----------------------------------------------------
HAVE_CREDENTIALS=1
if [ ! -f devices.json ]; then
    HAVE_CREDENTIALS=0
    say "Device credentials"
    echo "No devices.json found. The app needs it to talk to your probe."
    echo "Have your Tuya Access ID and Access Secret ready (see README.md,"
    echo "\"First-Time Tuya Setup\")."
    if [ -t 0 ]; then
        read -r -p "Run the tinytuya wizard now? [Y/n] " answer
        case "${answer:-y}" in
            [Yy]*) venv/bin/python -m tinytuya wizard || warn "The wizard did not finish." ;;
        esac
        [ -f devices.json ] && HAVE_CREDENTIALS=1
    fi
fi
# The files the wizard writes hold device keys and the cloud API secret
for f in devices.json tinytuya.json snapshot.json tuya-raw.json; do
    if [ -f "$f" ]; then chmod 600 "$f"; fi
done

# --- systemd service --------------------------------------------------------
if [ "$INSTALL_SERVICE" -eq 1 ]; then
    if ! command -v systemctl >/dev/null 2>&1; then
        warn "systemd not found, skipping the service. Start the app with: venv/bin/python app.py"
    else
        say "Installing the ${SERVICE_NAME} service (needs sudo)"
        render_service | sudo tee "/etc/systemd/system/${SERVICE_NAME}.service" >/dev/null
        sudo systemctl daemon-reload
        sudo systemctl enable "${SERVICE_NAME}"
        if [ "$HAVE_CREDENTIALS" -eq 1 ]; then
            sudo systemctl restart "${SERVICE_NAME}"
            sleep 3
            if systemctl is-active --quiet "${SERVICE_NAME}"; then
                echo "Service is running."
            else
                warn "Service did not start. Check: sudo journalctl -u ${SERVICE_NAME} -n 50"
            fi
        else
            echo "Service installed but not started, because devices.json is missing."
        fi
    fi
fi

# --- Summary ----------------------------------------------------------------
IP_ADDR="$(hostname -I 2>/dev/null | awk '{print $1}')"
say "Done"
if [ "$HAVE_CREDENTIALS" -eq 1 ]; then
    echo "Open http://${IP_ADDR:-<this-pi-ip>}:${PORT} from a phone or computer on the same network."
else
    echo "Next steps:"
    echo "  1. cd ${APP_DIR} && venv/bin/python -m tinytuya wizard"
    if [ "$INSTALL_SERVICE" -eq 1 ]; then
        echo "  2. sudo systemctl restart ${SERVICE_NAME}"
    else
        echo "  2. venv/bin/python app.py"
    fi
    echo "  3. Open http://${IP_ADDR:-<this-pi-ip>}:${PORT}"
fi
if [ "$INSTALL_SERVICE" -eq 1 ]; then
    echo "Logs: sudo journalctl -u ${SERVICE_NAME} -f"
fi
