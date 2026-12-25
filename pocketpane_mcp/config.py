"""Where the logs of WebDriverAgent and what is remembered about the iPhones go."""
import os
from pathlib import Path

# The folder of the PocketPane app, on purpose: both remember the same iPhones, and this server sees when the app
# shows the screen of the iPhone, so as not to freeze its picture.
APP_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PocketPane"
