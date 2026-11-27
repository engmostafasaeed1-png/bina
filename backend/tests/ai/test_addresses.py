"""Provider addresses: https anywhere, plain http only to this machine or a private network."""

import pytest

from app.ai.addresses import check_address

REFUSED = "invalid_provider_address"


@pytest.mark.parametrize(
    "url",
    [
        "https://api.x.ai/v1",
        "https://api.x.ai/v1/",
        "https://example.com:8443/v1",
        "http://localhost:11434/v1",
        "http://127.0.0.1:8000/v1",
        "http://[::1]:8000/v1",
        "http://host.docker.internal:11434/v1",
        "http://192.168.1.5/v1",
        "http://10.1.2.3:8080/v1",
        "http://172.16.0.9/v1",
        "http://172.31.255.254/v1",
        "http://LOCALHOST:11434/v1",
        "http://HOST.DOCKER.INTERNAL:11434/v1",
        "http://[::1]/v1",
    ],
)
def test_allowed(url: str) -> None:
    assert check_address(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "http://api.x.ai/v1",  # http to a public host
        "ftp://x",
        "file:///etc/passwd",
        "https://",
        "https:///v1",
        "http://8.8.8.8/v1",
        "http://172.32.0.1/v1",  # just outside 172.16.0.0/12
        "http://172.15.0.1/v1",
        "http://localhost.evil.com/v1",  # looks local, is not
        "http://127.0.0.1.nip.io/v1",
        "http://192.168.1.5.evil.com/v1",
        "https://u:p@x.example/v1",
        "https://user@x.example/v1",
        "http://u:p@localhost/v1",
        "https://x.example/v1#frag",
        "https://x.example/v1#",
        "https://x.example/v1?key=abc",  # the connector appends /chat/completions
        "https://x.example/v1?",
        "http://localhost:11434/v1?x=1",
        "https://x.example\\@evil.com/v1",
        "https://x.example:notaport/v1",
        "https://169.254.169.254/latest",  # cloud metadata, even over https
        "http://169.254.169.254/latest",
        "https://0.0.0.0/v1",
        "http://[::ffff:127.0.0.1]/v1",
        " https://api.x.ai/v1",
        "https://api.x.ai/ v1",
        "https://[fd00:ec2::254]/latest",
        "https://100.100.100.200/latest",
        "http://100.100.100.200/latest",
        "https://x.example:0/v1",
        "https://[::ffff:169.254.169.254]/latest",
        "http://[::ffff:127.0.0.1]:11434/v1",
        "http://[fe80::1]/v1",
        "http://[fc00::1]/v1",
        "http://[::]/v1",
        "http://2130706433/v1",  # 127.0.0.1 as one number
        "http://0177.0.0.1/v1",  # octal
        "http://0x7f.1/v1",
        "http://127.1/v1",
        "http://localhost./v1",
        "http://localhost@evil.com/v1",
        "http://evil.com#@localhost/v1",
        "http://local\thost/v1",
        "http://localhost\x00.evil.com/v1",
        "http://:8080",
        "",
        "api.x.ai/v1",
        "//api.x.ai/v1",
    ],
)
def test_refused(url: str) -> None:
    assert check_address(url) == REFUSED
