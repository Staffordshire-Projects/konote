"""Shared utility functions used across multiple apps."""
import ipaddress

from django.shortcuts import redirect


# Address ranges used inside hosting platforms (Docker, Railway, Azure)
# for proxy-to-app traffic. Listed explicitly because ipaddress's
# is_private also covers public documentation ranges.
_INTERNAL_NETWORKS = [
    ipaddress.ip_network(n) for n in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
        "127.0.0.0/8", "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10",
    )
]


def _parse_ip(value):
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _is_trusted_proxy(ip):
    """True for internal addresses and any TRUSTED_PROXY_CIDRS."""
    from django.conf import settings

    if any(ip in net for net in _INTERNAL_NETWORKS if net.version == ip.version):
        return True
    for cidr in getattr(settings, "TRUSTED_PROXY_CIDRS", ()):
        try:
            if ip in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


def get_client_ip(request):
    """Get the visitor's IP address when the app runs behind a reverse proxy.

    Each proxy appends the address it received the request from to
    X-Forwarded-For, so the right-hand entries are written by our own
    infrastructure and the left-hand entries can be anything the visitor
    sent. We walk the list from the right, skip our own proxies
    (private/internal addresses and TRUSTED_PROXY_CIDRS) and return the
    first address left. Taking the left-most entry instead would let a
    visitor pick any IP they like and dodge lockouts and rate limits.

    Falls back to the right-most valid entry (if every entry looks like a
    proxy) and then to REMOTE_ADDR.

    Also used as RATELIMIT_IP_META_KEY so django-ratelimit counts per
    visitor rather than per proxy.
    """
    remote_addr = request.META.get("REMOTE_ADDR", "")
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if not forwarded:
        return remote_addr

    entries = [ip for ip in (_parse_ip(p) for p in forwarded.split(",")) if ip]
    if not entries:
        return remote_addr
    for ip in reversed(entries):
        if not _is_trusted_proxy(ip):
            return str(ip)
    return str(entries[-1])


def is_embed_request(request):
    """Check if request is in embed mode (?embed=1)."""
    return request.GET.get("embed") == "1"


def redirect_preserving_embed(request, url_name, **kwargs):
    """Redirect while preserving ?embed=1 if present."""
    resp = redirect(url_name, **kwargs)
    if is_embed_request(request):
        sep = "&" if "?" in resp["Location"] else "?"
        resp["Location"] += f"{sep}embed=1"
    return resp
