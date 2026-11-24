"""DEV ONLY: the public half of the committed dev/test licence key pair.

The release image build deletes this file (see backend/Dockerfile). Nothing outside
`app/licensing/keys.py` may import it.
"""

DEV_KEY_ID = "dev-1"

DEV_PUBLIC_KEY = """\
-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEADdvAN0HljEgekVEb5lOgs4hRLufg11vWCQTSaoMVAB8=
-----END PUBLIC KEY-----
"""
