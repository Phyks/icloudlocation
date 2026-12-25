#!/usr/bin/env python3
import argparse
import configparser
import logging
import os
import signal
import sys
import time
import urllib.parse

import requests
from keyring.errors import NoKeyringError
from pyicloud import PyiCloudService
from pyicloud.exceptions import PyiCloudException
from requests.auth import HTTPBasicAuth

DEFAULT_POLL_INTERVAL = 300
DEFAULT_TOKEN_REFRESH_INTERVAL = 3600
BACKEND_TIMEOUT = 30


def load_config(config_str=None):
    """
    Load and parse config from string provided. Defaults to reading from stdin.
    """
    if config_str is None:
        config_str = sys.stdin.read()
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(config_str)
    return config


def get_icloud_location(api, iphone_name):
    """Request a Find My fix and read the matching device's latest data."""
    devices = api.devices
    devices.refresh(locate=True)
    for device in devices:
        status = device.status()
        if iphone_name in (status.get("deviceDisplayName") or ""):
            return device.location, status
    return None, None


def store_location_in_nextcloud(config, iphone_location, iphone_status):
    """
    Store provided iPhone location to Nextcloud.
    """
    nextcloud_location_args = {
        "user_agent": iphone_status["name"],
        "lat": iphone_location["latitude"],
        "lng": iphone_location["longitude"],
        "accuracy": iphone_location.get("horizontalAccuracy"),
        "timestamp": iphone_location["timeStamp"] // 1000,
        "altitude": iphone_location.get("altitude"),
        "battery": iphone_status["batteryLevel"],
    }
    r = requests.post(
        urllib.parse.urljoin(
            config["nextcloud"]["server"], "/apps/maps/api/1.0/devices"
        ),
        params=nextcloud_location_args,
        auth=HTTPBasicAuth(
            config["nextcloud"]["user"], config["nextcloud"]["password"]
        ),
        timeout=BACKEND_TIMEOUT,
    )
    r.raise_for_status()


def store_location_in_dawarich(config, iphone_location, iphone_status):
    """
    Store provided iPhone location to Dawarich.
    """
    dawarich_location_data = {
        "tid": iphone_status["name"],
        "lat": iphone_location["latitude"],
        "lon": iphone_location["longitude"],
        "acc": iphone_location.get("horizontalAccuracy"),
        "tst": iphone_location["timeStamp"] // 1000,
        "alt": iphone_location.get("altitude"),
        "batt": iphone_status["batteryLevel"],
        "_type": "location",
    }
    r = requests.post(
        urllib.parse.urljoin(config["dawarich"]["server"], "/api/v1/owntracks/points"),
        params={"api_key": config["dawarich"]["api_key"]},
        json={
            key: value
            for key, value in dawarich_location_data.items()
            if value is not None
        },
        timeout=BACKEND_TIMEOUT,
    )
    r.raise_for_status()


def poll_location(api, config, backend, store_location):
    location, status = get_icloud_location(api, config["apple"]["iPhone_name"])
    if status is None:
        logging.warning("No Find My device matches apple.iPhone_name")
        return False
    if not location or any(
        location.get(field) is None for field in ("latitude", "longitude", "timeStamp")
    ):
        logging.warning("Find My returned no usable location for the device")
        return False
    try:
        store_location(config, location, status)
    except requests.RequestException as error:
        # Exception messages can contain coordinates or a backend API key.
        logging.warning(
            "Could not post location to %s (%s)", backend, type(error).__name__
        )
        return False
    logging.info("Posted location to %s", backend)
    return True


def open_icloud(apple, password):
    options = {
        "password": password,
        "cookie_directory": apple["cookie_directory"],
        "pause_2fa": True,
        # The daemon schedules Find My reads and login on one thread.
        "refresh_interval": None,
    }
    try:
        return PyiCloudService(apple["email"], **options)
    except NoKeyringError:
        # A headless host can still resume a saved session without a keyring.
        api = PyiCloudService(apple["email"], authenticate=False, **options)
        try:
            api.authenticate()
        except BaseException:
            api.session.close()
            raise
        return api


def run(config, backend, poll_interval, token_refresh_interval, once, password):
    store_location = {
        "nextcloud": store_location_in_nextcloud,
        "dawarich": store_location_in_dawarich,
    }[backend]
    apple = config["apple"]
    api = None
    next_poll = next_token_refresh = time.monotonic()
    try:
        while True:
            if api is not None and time.monotonic() >= next_token_refresh:
                try:
                    # Request extended login rather than just validating the saved token.
                    api.authenticate(force_refresh=True)
                except (PyiCloudException, requests.RequestException, OSError) as error:
                    logging.warning(
                        "iCloud token renewal failed (%s)", type(error).__name__
                    )
                next_token_refresh = time.monotonic() + token_refresh_interval

            if time.monotonic() >= next_poll:
                try:
                    if api is None:
                        api = open_icloud(apple, password)
                        next_token_refresh = time.monotonic() + token_refresh_interval
                    posted = poll_location(api, config, backend, store_location)
                except (PyiCloudException, requests.RequestException, OSError) as error:
                    logging.warning(
                        "Could not read Find My location (%s)", type(error).__name__
                    )
                    posted = False
                if once:
                    return 0 if posted else 1
                next_poll = time.monotonic() + poll_interval

            next_run = next_poll if api is None else min(next_poll, next_token_refresh)
            time.sleep(max(0, next_run - time.monotonic()))
    finally:
        if api is not None:
            api.session.close()


def read_interval(config, option, default):
    if not config.has_section("daemon"):
        return default
    value = config["daemon"].getint(option, fallback=default)
    if value <= 0:
        raise ValueError(f"daemon.{option} must be a positive number of seconds")
    return value


def read_credential(section, option, file_variable):
    credential_file = os.environ.get(file_variable)
    if not credential_file:
        return section.get(option) or None
    try:
        with open(credential_file, encoding="utf-8") as credential:
            value = credential.read().rstrip("\r\n")
    except UnicodeError:
        raise ValueError(f"{file_variable} must contain UTF-8 text") from None
    except OSError as error:
        raise ValueError(f"Cannot read {file_variable}: {error.strerror}") from None
    if not value:
        raise ValueError(f"{file_variable} is empty")
    return value


def terminate(_signum, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(
        description="Post Find My locations to a self-hosted backend"
    )
    parser.add_argument("--config", help="INI file (default: read configuration from stdin)")
    parser.add_argument("--once", action="store_true", help="attempt a single location post")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )

    try:
        if args.config is None:
            config = load_config()
        else:
            with open(args.config, encoding="utf-8") as config_file:
                config = load_config(config_file.read())
        if "nextcloud" in config:
            backend, backend_options = "nextcloud", ("server", "user")
            credential_option, file_variable = "password", "NEXTCLOUD_PASSWORD_FILE"
        elif "dawarich" in config:
            backend, backend_options = "dawarich", ("server",)
            credential_option, file_variable = "api_key", "DAWARICH_API_KEY_FILE"
        else:
            raise ValueError("Configure a [nextcloud] or [dawarich] backend")
        for section, options in (
            ("apple", ("email", "cookie_directory", "iPhone_name")),
            (backend, backend_options),
        ):
            for option in options:
                if not config.get(section, option, fallback=""):
                    raise ValueError(f"Missing configuration: {section}.{option}")
        poll_interval = read_interval(config, "poll_interval", DEFAULT_POLL_INTERVAL)
        token_refresh_interval = read_interval(
            config, "token_refresh_interval", DEFAULT_TOKEN_REFRESH_INTERVAL
        )
        backend_credential = read_credential(
            config[backend], credential_option, file_variable
        )
        if backend_credential is None:
            raise ValueError(
                f"Set {file_variable} or configure {backend}.{credential_option}"
            )
        config[backend][credential_option] = backend_credential
        password = read_credential(config["apple"], "password", "ICLOUD_PASSWORD_FILE")
    except configparser.Error:
        parser.error("Invalid INI configuration")
    except (OSError, ValueError) as error:
        parser.error(str(error))

    signal.signal(signal.SIGTERM, terminate)
    try:
        return run(
            config, backend, poll_interval, token_refresh_interval, args.once, password
        )
    except KeyboardInterrupt:
        logging.info("Stopped")
        return 0


if __name__ == "__main__":
    sys.exit(main())
