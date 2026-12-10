"""Test helper: the example domains resolve without the network.

Tests that fake the browser still pass their URLs through the real address check (netpolicy),
which looked example.com up in live DNS, so a resolver hiccup failed them. Every other name
still resolves for real.
"""

import ipaddress
from unittest import mock

from piggyback import netpolicy

EXAMPLE_HOSTS = {"example.com", "example.org", "example.net"}
_real_addresses = netpolicy._addresses


def _addresses(name):
    if str(name).rstrip(".").lower() in EXAMPLE_HOSTS:
        return [ipaddress.ip_address("93.184.216.34")]
    return _real_addresses(name)


# Class or method decorator; adds no argument.
offline_dns = mock.patch("piggyback.netpolicy._addresses", new=_addresses)
