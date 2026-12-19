#!/usr/bin/env python3
"""
Griddle Temperature Monitor
Real-time temperature monitoring web app for ZFX-WT01/WT02 devices.
"""

from flask import Flask, render_template
from flask_socketio import SocketIO, emit
import tinytuya
import threading
import time
import json
import os
import re
from collections import deque
from datetime import datetime

app = Flask(__name__)
app.config['SECRET_KEY'] = 'griddle-monitor-secret'
socketio = SocketIO(app, cors_allowed_origins="*")


# Device type configurations
# WT01: K-type thermocouple, returns temperature directly (no division needed)
# WT02: NTC thermistor, returns temperature * 10
DEVICE_PROFILES = {
    'wt01': {
        'name': 'ZFX-WT01 (K-type thermocouple)',
        'temp_divisor': 1,      # Temperature returned directly
        'humidity_divisor': 10,
        # No humidity sensor: on the WT01, DP 102 tracks the temperature
        # in Fahrenheit, so it must not be shown as humidity
        'has_humidity': False,
        'default_version': 3.5,
    },
    'wt02': {
        'name': 'ZFX-WT02 (NTC thermistor)',
        'temp_divisor': 10,     # Temperature * 10
        'humidity_divisor': 10,
        'has_humidity': True,
        'default_version': 3.4,
    },
}


def detect_device_type(device_info):
    """Detect device type from device info (name, model, product_name)."""
    # Check various fields for device type indicators
    fields_to_check = [
        device_info.get('name', ''),
        device_info.get('model', ''),
        device_info.get('product_name', ''),
    ]

    combined = ' '.join(fields_to_check).upper()

    if 'WT01' in combined or 'WT-01' in combined:
        return 'wt01'
    elif 'WT02' in combined or 'WT-02' in combined:
        return 'wt02'

    # Default to wt02 for backward compatibility
    return 'wt02'


def is_temperature_probe(device_info):
    """Check if a device is a supported temperature probe (WT01/WT02)."""
    fields_to_check = [
        device_info.get('name', ''),
        device_info.get('model', ''),
        device_info.get('product_name', ''),
    ]
    combined = ' '.join(fields_to_check).upper()
    return 'WT01' in combined or 'WT-01' in combined or 'WT02' in combined or 'WT-02' in combined


def find_device_in_list(devices, device_name=None, device_index=None):
    """Find a device in the devices list by name, index, or auto-detect."""
    if not devices:
        return None

    # If device_name specified, search for it
    if device_name:
        device_name_lower = device_name.lower()
        for device in devices:
            name = device.get('name', '').lower()
            model = device.get('model', '').lower()
            product_name = device.get('product_name', '').lower()
            device_id = device.get('id', '').lower()

            if (device_name_lower in name or
                device_name_lower in model or
                device_name_lower in product_name or
                device_name_lower == device_id):
                return device

        print(f"Warning: Device '{device_name}' not found")

    # If device_index specified, use it
    if device_index is not None:
        if 0 <= device_index < len(devices):
            return devices[device_index]
        else:
            print(f"Warning: Device index {device_index} out of range")

    # Auto-detect: find the first temperature probe device (WT01/WT02)
    for device in devices:
        if is_temperature_probe(device):
            print(f"Auto-detected temperature probe: {device.get('name', device.get('id'))}")
            return device

    # No temperature probe found, show available devices and fail gracefully
    print("No ZFX-WT01/WT02 temperature probe found in devices.json")
    print("Available devices:")
    for i, d in enumerate(devices):
        print(f"  [{i}] {d.get('name', 'Unknown')} ({d.get('product_name', d.get('id'))})")
    print("\nUse TUYA_DEVICE_INDEX=N to select a specific device")

    return None


def load_device_config():
    """
    Load device configuration from environment variables or devices.json.

    Environment variables:
        TUYA_DEVICE_ID: Device ID (required if not using devices.json)
        TUYA_LOCAL_KEY: Local key (required if not using devices.json)
        TUYA_VERSION: Protocol version (default: auto-detect or 3.5)
        TUYA_DEVICE_TYPE: Force device type ('wt01' or 'wt02')
        TUYA_DEVICE_NAME: Select device by name from devices.json
        TUYA_DEVICE_INDEX: Select device by index from devices.json (0-based)
    """
    # Check for direct device credentials in environment
    device_id = os.environ.get('TUYA_DEVICE_ID')
    local_key = os.environ.get('TUYA_LOCAL_KEY')
    env_version = os.environ.get('TUYA_VERSION')
    env_device_type = os.environ.get('TUYA_DEVICE_TYPE', '').lower()

    if device_id and local_key:
        # Using environment variables directly
        device_type = env_device_type if env_device_type in DEVICE_PROFILES else 'wt02'
        profile = DEVICE_PROFILES[device_type]
        version = float(env_version) if env_version else profile['default_version']

        return {
            'id': device_id,
            'key': local_key,
            'version': version,
            'type': device_type,
            'profile': profile,
        }

    # Fall back to devices.json
    devices_file = os.path.join(os.path.dirname(__file__), 'devices.json')
    if os.path.exists(devices_file):
        with open(devices_file, 'r') as f:
            devices = json.load(f)

            if devices:
                # Find device by name or index
                device_name = os.environ.get('TUYA_DEVICE_NAME')
                device_index_str = os.environ.get('TUYA_DEVICE_INDEX')
                device_index = int(device_index_str) if device_index_str else None

                device = find_device_in_list(devices, device_name, device_index)

                if not device:
                    raise ValueError(
                        "No compatible temperature probe found in devices.json.\n"
                        "Supported devices: ZFX-WT01, ZFX-WT02\n"
                        "Use TUYA_DEVICE_INDEX=N to select a specific device from the list above."
                    )

                if device:
                    # Auto-detect device type or use environment override
                    if env_device_type in DEVICE_PROFILES:
                        device_type = env_device_type
                    else:
                        device_type = detect_device_type(device)

                    profile = DEVICE_PROFILES[device_type]

                    # Use version from device, env, or profile default
                    if env_version:
                        version = float(env_version)
                    elif device.get('version'):
                        version = float(device['version'])
                    else:
                        version = profile['default_version']

                    return {
                        'id': device['id'],
                        'key': device['key'],
                        'version': version,
                        'type': device_type,
                        'profile': profile,
                        'name': device.get('name', 'Unknown'),
                    }

    raise ValueError(
        "No device configuration found. Either:\n"
        "  1. Run 'python -m tinytuya wizard' to create devices.json, or\n"
        "  2. Set TUYA_DEVICE_ID and TUYA_LOCAL_KEY environment variables\n"
        "\n"
        "Optional environment variables:\n"
        "  TUYA_DEVICE_NAME  - Select device by name from devices.json\n"
        "  TUYA_DEVICE_INDEX - Select device by index (0-based)\n"
        "  TUYA_DEVICE_TYPE  - Force device type: 'wt01' or 'wt02'\n"
        "  TUYA_VERSION      - Protocol version (e.g., '3.4' or '3.5')"
    )


# Load device configuration
DEVICE_CONFIG = load_device_config()
DEVICE_ID = DEVICE_CONFIG['id']
LOCAL_KEY = DEVICE_CONFIG['key']
VERSION = DEVICE_CONFIG['version']
DEVICE_TYPE = DEVICE_CONFIG['type']
DEVICE_PROFILE = DEVICE_CONFIG['profile']

# Current device IP (discovered automatically)
device_ip = None

# Temperature history (30 minutes at 2-second intervals = 900 readings)
MAX_HISTORY = 900
temperature_history = deque(maxlen=MAX_HISTORY)

# Polling control
polling_active = True
consecutive_errors = 0
bad_readings = 0
scan_in_progress = False
scan_lock = threading.Lock()


def discover_device_ip():
    """Scan network to find device IP by device ID."""
    global device_ip, scan_in_progress

    if not scan_lock.acquire(blocking=False):
        # Another thread is already scanning: wait for it and use its result
        with scan_lock:
            return device_ip

    scan_in_progress = True
    try:
        print(f"Scanning network for device {DEVICE_ID}...")
        devices = tinytuya.deviceScan(verbose=False, maxretry=2)
        for ip, info in devices.items():
            if info.get('gwId') == DEVICE_ID:
                device_ip = ip
                print(f"Found device at {ip}")
                return ip
        print("Device not found in scan")
        return None
    except Exception as e:
        print(f"Scan error: {e}")
        return None
    finally:
        scan_in_progress = False
        scan_lock.release()


def celsius_to_fahrenheit(celsius):
    """Convert Celsius to Fahrenheit."""
    return (celsius * 9/5) + 32


def get_device_status():
    """Connect to device and read status."""
    global device_ip, consecutive_errors

    # If scan is in progress, return scanning state
    if scan_in_progress:
        return {'scanning': True}

    if not device_ip:
        discover_device_ip()
        if not device_ip:
            consecutive_errors += 1
            return {'Error': 'Device not found on network'}

    device = None
    try:
        device = tinytuya.Device(
            dev_id=DEVICE_ID,
            address=device_ip,
            local_key=LOCAL_KEY,
            version=VERSION
        )
        device.set_socketTimeout(3)
        # Fail fast: the poll loop does its own retrying with backoff
        device.set_socketRetryLimit(1)
        status = device.status() or {'Error': 'No response from device'}
    except Exception as e:
        status = {'Error': str(e)}
    finally:
        # Always release the socket: these probes accept very few
        # simultaneous local connections
        if device is not None:
            try:
                device.close()
            except Exception:
                pass

    if 'dps' in status:
        consecutive_errors = 0
        return status

    consecutive_errors += 1
    if consecutive_errors == 1 or consecutive_errors % 10 == 0:
        print(f"Device read failed ({consecutive_errors} in a row): "
              f"{status.get('Error', status)}")
    # The device may have changed IP: re-scan now and then, not constantly
    if consecutive_errors % 10 == 0:
        device_ip = None

    return status


def is_number(value):
    """True for real numeric readings (bool is not a reading)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def poll_once():
    """Read the device once and emit the result to all clients."""
    global bad_readings

    status = get_device_status()

    # If scanning, emit scanning state and skip
    if status.get('scanning'):
        socketio.emit('temperature_update', {
            'scanning': True,
            'timestamp': datetime.now().strftime('%H:%M:%S')
        })
        return

    if 'dps' not in status:
        socketio.emit('temperature_update', {
            'error': status.get('Error', 'Unknown error'),
            'timestamp': datetime.now().strftime('%H:%M:%S')
        })
        return

    dps = status['dps']
    raw_temp = dps.get('101')
    if not is_number(raw_temp):
        # Partial or malformed answer: never report it as 0 degrees.
        # Skip a stray one, flag an error if it keeps happening.
        bad_readings += 1
        if bad_readings >= 3:
            socketio.emit('temperature_update', {
                'error': 'No temperature in device response',
                'timestamp': datetime.now().strftime('%H:%M:%S')
            })
        return
    bad_readings = 0

    # Use device profile for correct divisors
    temp_c = raw_temp / DEVICE_PROFILE['temp_divisor']
    temp_f = celsius_to_fahrenheit(temp_c)
    has_humidity = DEVICE_PROFILE.get('has_humidity', True)
    raw_humidity = dps.get('102')
    if has_humidity and is_number(raw_humidity):
        humidity = raw_humidity / DEVICE_PROFILE['humidity_divisor']
    else:
        has_humidity = False
        humidity = 0

    reading = {
        'temp_f': round(temp_f, 1),
        'temp_c': round(temp_c, 1),
        'humidity': round(humidity, 1),
        'has_humidity': has_humidity,
    }
    timestamp = datetime.now().strftime('%H:%M')

    # Store in history
    temperature_history.append(dict(reading, time=timestamp))

    # Emit to all connected clients
    socketio.emit('temperature_update', dict(reading, timestamp=timestamp))


def poll_temperature():
    """Background thread to poll temperature and emit updates."""
    while polling_active:
        try:
            poll_once()
        except Exception as e:
            # Never let one bad reading kill the polling thread: the web
            # server would keep running with a frozen page
            print(f"Polling error: {e!r}")

        # Poll every 2s when healthy; back off (up to 30s) while failing so
        # an unreachable device is not hammered with connections and scans
        time.sleep(min(30, 2 * (1 + consecutive_errors)))


@app.route('/')
def index():
    """Serve the main page."""
    return render_template('index.html')


@socketio.on('connect')
def handle_connect():
    """Handle client connection - send history."""
    # Send temperature history to the connecting client only
    emit('history', list(temperature_history))


@socketio.on('disconnect')
def handle_disconnect():
    """Handle client disconnection."""
    pass


@socketio.on('rescan')
def handle_rescan():
    """Handle rescan request from client."""
    print("Rescan requested by client...")
    # Keep the current IP while scanning: a scan that misses the device
    # must not throw away an address that works
    new_ip = discover_device_ip()
    if new_ip:
        emit('rescan_result', {'success': True, 'ip': new_ip})
    else:
        emit('rescan_result', {'success': False, 'error': 'Device not found'})


def start_polling():
    """Start the background polling thread."""
    thread = threading.Thread(target=poll_temperature, daemon=True)
    thread.start()


if __name__ == '__main__':
    print("Starting Griddle Temperature Monitor...")
    print(f"Device: {DEVICE_CONFIG.get('name', 'Unknown')}")
    print(f"Device ID: {DEVICE_ID}")
    print(f"Device Type: {DEVICE_PROFILE['name']}")
    print(f"Protocol Version: {VERSION}")
    print(f"Temperature Divisor: {DEVICE_PROFILE['temp_divisor']}")
    print("Discovering device on network...")
    discover_device_ip()
    if device_ip:
        print(f"Device found at {device_ip}")
    else:
        print("Warning: Device not found, will retry during polling")
    start_polling()
    # debug must stay off: the reloader forks a second process that also
    # polls, so two pollers fight over the device (and the debugger console
    # would be exposed to the whole LAN)
    socketio.run(app, host='0.0.0.0', port=5001, debug=False, allow_unsafe_werkzeug=True)
