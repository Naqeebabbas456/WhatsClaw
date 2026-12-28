"""WhatsClaw: connect a WhatsApp personal agent to AI coding agents."""
import warnings

__version__ = "0.3.0"

# Apple's own Python is built with LibreSSL, and urllib3 then prints a long warning on every command. It is harmless
# for what WhatsClaw does (plain HTTPS requests), so it is hidden. This must run before anything imports requests.
warnings.filterwarnings("ignore", message=r"urllib3 v2 only supports OpenSSL 1\.1\.1\+")
