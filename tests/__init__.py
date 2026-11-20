"""Test package root for AEOLUS. Installs hermetic network guard on test discovery."""
try:
    from .helpers import install_network_guard
except ImportError:
    from helpers import install_network_guard

install_network_guard()

